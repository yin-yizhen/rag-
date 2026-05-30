from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.services.parsing import ParsedDocument, ParsedElement
from app.services.storage import StorageService


HEADING_PATTERNS = [
    re.compile(r"^第[一二三四五六七八九十百千万\d]+章\s*.+"),
    re.compile(r"^[一二三四五六七八九十]+、.+"),
    re.compile(r"^\d{1,2}(?:\.\d{1,2})+\s*.+"),
    re.compile(r"^（[一二三四五六七八九十]+）.+"),
    re.compile(r"^(?:引言|前言|绪论|结语|摘要)$"),
]
FIGURE_CAPTION_PATTERN = re.compile(
    r"^(?:图\s*\d+(?:[-.]\d+)*\s+.+|Figure\s+\d+(?:[-.]\d+)*\s+.+)",
    re.IGNORECASE,
)
TABLE_CAPTION_PATTERN = re.compile(
    r"^(?:表\s*\d+(?:[-.]\d+)*\s*.+|Table\s+\d+(?:[-.]\d+)*\s+.+)",
    re.IGNORECASE,
)
PAGE_NUMBER_PATTERN = re.compile(
    r"^(?:\d+|[IVXLCDM]+|[ivxlcdm]+)$"
)
MAJOR_ORDINAL_PATTERN = re.compile(
    r"(?:第一|第二|第三|第四|第五|第六|第七|第八|第九|第十)[，,、]"
)
MINOR_ORDINAL_PATTERN = re.compile(
    r"(?:一是|二是|三是|四是|五是|六是|七是|八是|九是|十是)"
)


def chunk_pages(
    project_id: str,
    file_id: str,
    pages: list[dict[str, Any]] | ParsedDocument,
    *,
    parent_chunk_max_chars: int = 1800,
    child_chunk_size: int = 700,
    child_chunk_overlap: int = 80,
    storage_service: StorageService | None = None,
) -> list[dict[str, Any]]:
    elements = _normalize_pages(pages)
    repeated_lines = _repeated_header_footer_lines(elements)
    factory = _ChunkFactory(project_id, file_id)
    section = _SectionAccumulator()
    figure_objects_by_page: dict[int, list[dict[str, Any]]] = {}
    figure_captions: list[dict[str, Any]] = []
    pending_table_caption = ""

    for element in elements:
        text = _element_text(element).strip()
        page = int(element["page"])
        element_type = element["type"]

        if element_type == "text":
            if _is_noise_line(text, repeated_lines):
                continue
            if _is_cover_page_text(element, text, section.heading_path):
                continue
            inline_heading, inline_body = _split_inline_heading_block(text)
            if inline_heading and inline_body:
                section.flush(
                    factory,
                    parent_chunk_max_chars=parent_chunk_max_chars,
                    child_chunk_size=child_chunk_size,
                    child_chunk_overlap=child_chunk_overlap,
                )
                section.heading_path = _updated_heading_path(
                    section.heading_path, inline_heading
                )
                section.add(inline_body, page)
                continue
            if _is_heading(text):
                section.flush(
                    factory,
                    parent_chunk_max_chars=parent_chunk_max_chars,
                    child_chunk_size=child_chunk_size,
                    child_chunk_overlap=child_chunk_overlap,
                )
                section.heading_path = _updated_heading_path(
                    section.heading_path, text
                )
                continue
            if not section.heading_path and _is_top_margin_text(element):
                continue
            if FIGURE_CAPTION_PATTERN.match(text):
                caption = factory.make(
                    object_type="figure_caption",
                    display_text=text,
                    embedding_text=_join_heading_text(
                        section.heading_path,
                        text,
                        section.nearby_text(),
                    ),
                    page_start=page,
                    page_end=page,
                    heading_path=section.heading_path,
                    metadata={
                        "page": page,
                        "bbox": element.get("bbox"),
                        "heading_path": list(section.heading_path),
                    },
                )
                figure_captions.append(caption)
                continue
            if TABLE_CAPTION_PATTERN.match(text):
                pending_table_caption = text
                continue
            if text:
                section.add(text, page)
            continue

        if element_type == "table":
            section.flush(
                factory,
                parent_chunk_max_chars=parent_chunk_max_chars,
                child_chunk_size=child_chunk_size,
                child_chunk_overlap=child_chunk_overlap,
            )
            _create_table_chunks(
                factory,
                _with_table_caption(element, pending_table_caption),
                page,
                section.heading_path,
                storage_service=storage_service,
            )
            pending_table_caption = ""
            continue

        if element_type == "image":
            image_path = str(element.get("image_path") or "")
            image_exported = element.get("image_exported")
            if image_exported is None:
                image_exported = bool(image_path and Path(image_path).exists())
            image_placeholder = element.get("image_placeholder")
            if image_placeholder is None:
                image_placeholder = not image_exported
            figure = factory.make(
                object_type="figure_object",
                display_text=image_path,
                embedding_text="",
                page_start=page,
                page_end=page,
                heading_path=section.heading_path,
                metadata={
                    "image_path": image_path,
                    "bbox": element.get("bbox"),
                    "page": page,
                    "heading_path": list(section.heading_path),
                    "image_exported": bool(image_exported),
                    "image_placeholder": bool(image_placeholder),
                },
            )
            figure_objects_by_page.setdefault(page, []).append(figure)

    section.flush(
        factory,
        parent_chunk_max_chars=parent_chunk_max_chars,
        child_chunk_size=child_chunk_size,
        child_chunk_overlap=child_chunk_overlap,
    )
    _link_figure_captions(figure_captions, figure_objects_by_page)
    return factory.chunks


class _ChunkFactory:
    def __init__(self, project_id: str, file_id: str):
        self.project_id = project_id
        self.file_id = file_id
        self.chunks: list[dict[str, Any]] = []
        self._next_id = 1

    def make(
        self,
        *,
        object_type: str,
        display_text: str,
        embedding_text: str,
        page_start: int | None,
        page_end: int | None,
        heading_path: list[str],
        parent_id: str | None = None,
        target_object_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        chunk = {
            "id": f"{self.file_id}-{self._next_id}",
            "project_id": self.project_id,
            "file_id": self.file_id,
            "object_type": object_type,
            "display_text": display_text,
            "embedding_text": embedding_text,
            "page_start": page_start,
            "page_end": page_end,
            "heading_path": list(heading_path),
            "parent_id": parent_id,
            "target_object_id": target_object_id,
            "metadata": metadata or {},
        }
        self._next_id += 1
        self.chunks.append(chunk)
        return chunk


class _SectionAccumulator:
    def __init__(self):
        self.heading_path: list[str] = []
        self.paragraphs: list[tuple[str, int, int]] = []

    def add(self, text: str, page: int) -> None:
        for paragraph in _split_paragraphs(text):
            if self.paragraphs and _should_merge_paragraph_fragment(
                self.paragraphs[-1][0], paragraph, self.paragraphs[-1][2], page
            ):
                previous_text, page_start, _page_end = self.paragraphs[-1]
                self.paragraphs[-1] = (
                    _join_pdf_paragraph_fragments(previous_text, paragraph),
                    page_start,
                    page,
                )
                continue
            self.paragraphs.append((paragraph, page, page))

    def nearby_text(self) -> str:
        if not self.paragraphs:
            return ""
        return self.paragraphs[-1][0]

    def flush(
        self,
        factory: _ChunkFactory,
        *,
        parent_chunk_max_chars: int,
        child_chunk_size: int,
        child_chunk_overlap: int,
    ) -> None:
        if not self.paragraphs:
            return

        paragraphs = _split_accumulated_semantic_items(self.paragraphs)
        for parent_group in _parent_groups(paragraphs, parent_chunk_max_chars):
            section_text = "\n\n".join(text for text, _page_start, _page_end in parent_group)
            page_start = min(item_page_start for _text, item_page_start, _page_end in parent_group)
            page_end = max(item_page_end for _text, _page_start, item_page_end in parent_group)
            parent = factory.make(
                object_type="parent_chunk",
                display_text=section_text,
                embedding_text="",
                page_start=page_start,
                page_end=page_end,
                heading_path=self.heading_path,
                metadata={"source": "section"},
            )
            for text, item_page_start, item_page_end in parent_group:
                for child_text in _sliding_text_chunks(
                    text, child_chunk_size, child_chunk_overlap
                ):
                    factory.make(
                        object_type="paragraph_chunk",
                        display_text=child_text,
                        embedding_text=_join_heading_text(self.heading_path, child_text),
                        page_start=item_page_start,
                        page_end=item_page_end,
                        heading_path=self.heading_path,
                        parent_id=parent["id"],
                        metadata={"page": item_page_start, "page_start": item_page_start, "page_end": item_page_end},
                    )
        self.paragraphs = []


def _normalize_pages(pages: list[dict[str, Any]] | ParsedDocument) -> list[dict[str, Any]]:
    if isinstance(pages, ParsedDocument):
        normalized = [
            {
                "page": element.page,
                "type": element.element_type,
                "text": element.text,
                "bbox": element.bbox,
                "rows": element.rows,
                "caption": element.caption,
                **element.metadata,
            }
            for element in pages.elements
        ]
        return sorted(normalized, key=_element_sort_key)

    normalized: list[dict[str, Any]] = []
    for page in pages:
        page_number = int(page["page"])
        for element in page.get("elements", []):
            normalized.append({"page": page_number, **element})
    return sorted(normalized, key=_element_sort_key)


def _element_sort_key(element: dict[str, Any]) -> tuple[int, float]:
    page = int(element["page"])
    bbox = element.get("bbox") or [0, 0]
    if element.get("type") == "table":
        page_bboxes = element.get("page_bboxes") or {}
        first_page_bbox = page_bboxes.get(page) or page_bboxes.get(str(page))
        if first_page_bbox:
            bbox = first_page_bbox[0]
    return (page, float(bbox[1]) if len(bbox) >= 2 else 0.0)


def _element_text(element: dict[str, Any]) -> str:
    return str(element.get("text") or element.get("caption") or "")


def _is_noise_line(text: str, repeated_lines: set[str]) -> bool:
    return (
        not text
        or text in repeated_lines
        or bool(PAGE_NUMBER_PATTERN.match(text))
        or _looks_like_table_of_contents(text)
    )


def _is_cover_page_text(
    element: dict[str, Any], text: str, heading_path: list[str]
) -> bool:
    if heading_path:
        return False
    page = int(element.get("page") or 0)
    if page > 2:
        return False
    stripped = text.strip()
    if not stripped or len(stripped) > 90:
        return False
    if re.search(r"\d{4}\s*年\s*\d{1,2}\s*月?$", stripped):
        return True
    if any(keyword in stripped for keyword in ("课题组", "编制组", "自然资源", "规划局")):
        return True
    if stripped.endswith(("报告", "方案", "规划", "说明", "成果")) and not re.search(
        r"[。！？；;]", stripped
    ):
        return True
    return False


def _looks_like_table_of_contents(text: str) -> bool:
    stripped = text.strip()
    if stripped == "目录":
        return True
    dot_leaders = len(re.findall(r"\.{6,}|…{2,}", stripped))
    if dot_leaders >= 2:
        return True
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    if len(lines) >= 2:
        toc_lines = sum(1 for line in lines if re.search(r"(?:\.{4,}|…+)\s*\d+\s*$", line))
        return toc_lines / len(lines) >= 0.5
    return False


def _is_top_margin_text(element: dict[str, Any]) -> bool:
    bbox = element.get("bbox") or []
    return len(bbox) >= 4 and float(bbox[1]) <= 40


def _repeated_header_footer_lines(elements: list[dict[str, Any]]) -> set[str]:
    pages_by_text: dict[str, set[int]] = {}
    for element in elements:
        if element["type"] != "text":
            continue
        text = _element_text(element).strip()
        if not text:
            continue
        bbox = element.get("bbox") or []
        is_margin = len(bbox) >= 4 and (float(bbox[1]) <= 40 or float(bbox[3]) >= 760)
        if is_margin:
            pages_by_text.setdefault(text, set()).add(int(element["page"]))
    return {text for text, pages in pages_by_text.items() if len(pages) >= 2}


def _is_heading(text: str) -> bool:
    return any(pattern.match(text) for pattern in HEADING_PATTERNS)


def _split_inline_heading_block(text: str) -> tuple[str, str]:
    parts = [part.strip() for part in text.splitlines()]
    if len(parts) < 2:
        return "", ""
    heading = parts[0]
    body = "\n".join(part for part in parts[1:] if part)
    if not body or not _is_heading(heading):
        return "", ""
    return heading, body


def _updated_heading_path(current: list[str], heading: str) -> list[str]:
    level = _heading_level(heading)
    return [*current[: max(level - 1, 0)], heading]


def _heading_level(heading: str) -> int:
    if heading.startswith("第") and "章" in heading:
        return 1
    if re.match(r"^[一二三四五六七八九十]+、", heading):
        return 1
    if re.match(r"^\d{1,2}(?:\.\d{1,2})+", heading):
        return heading.split()[0].count(".") + 1
    if heading.startswith("（"):
        return 3
    return 1


def _split_paragraphs(text: str) -> list[str]:
    paragraphs: list[str] = []
    for part in re.split(r"\n\s*\n", text):
        stripped = part.strip()
        if not stripped:
            continue
        for numbered_item in _split_inline_numbered_items(stripped):
            paragraphs.extend(_split_chinese_semantic_items(numbered_item))
    return paragraphs


def _split_inline_numbered_items(text: str) -> list[str]:
    matches = list(re.finditer(r"(?:（\d+）|\(\d+\))", text))
    if not matches:
        return [text]
    if len(matches) == 1 and matches[0].start() == 0:
        return [text]
    parts: list[str] = []
    if matches[0].start() > 0:
        prefix = text[: matches[0].start()].strip()
        if prefix:
            parts.append(prefix)
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        item = text[match.start() : end].strip()
        if item:
            parts.append(item)
    return parts


def _split_chinese_semantic_items(text: str) -> list[str]:
    major_items = _split_by_markers(text, MAJOR_ORDINAL_PATTERN)
    if len(major_items) > 1:
        return major_items
    if len(text) > 900:
        minor_items = _split_by_markers(text, MINOR_ORDINAL_PATTERN)
        if len(minor_items) > 1:
            return minor_items
    return [text]


def _split_accumulated_semantic_items(
    paragraphs: list[tuple[str, int, int]],
) -> list[tuple[str, int, int]]:
    split_items: list[tuple[str, int, int]] = []
    for text, page_start, page_end in paragraphs:
        for item in _split_chinese_semantic_items(text):
            split_items.append((item, page_start, page_end))
    return split_items


def _split_by_markers(text: str, pattern: re.Pattern[str]) -> list[str]:
    matches = list(pattern.finditer(text))
    if len(matches) < 2:
        if len(matches) == 1 and matches[0].start() > 0:
            prefix = text[: matches[0].start()].strip()
            item = text[matches[0].start() :].strip()
            if _prefix_introduces_enumeration(prefix):
                return [part for part in (prefix, item) if part]
        return [text]

    parts: list[str] = []
    if matches[0].start() > 0:
        prefix = text[: matches[0].start()].strip()
        if prefix:
            parts.append(prefix)

    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        item = text[match.start() : end].strip()
        if item:
            parts.append(item)
    return parts


def _prefix_introduces_enumeration(prefix: str) -> bool:
    return prefix.endswith(("：", ":")) and any(
        keyword in prefix for keyword in ("如下", "以下", "问题", "建议", "包括", "方面")
    )


def _should_merge_paragraph_fragment(
    previous: str, current: str, previous_page_end: int, current_page: int
) -> bool:
    if current_page != previous_page_end + 1:
        return False
    previous = previous.strip()
    current = current.strip()
    if not previous or not current:
        return False
    if _is_heading(current) or FIGURE_CAPTION_PATTERN.match(current):
        return False
    if re.search(r"[。！？!?；;：:]$|[.](?:\s*)$", previous):
        return False
    return bool(
        re.search(r"[，,、（(《“\"']$", previous)
        or not re.search(r"[。！？!?；;]$", previous)
    )


def _join_pdf_paragraph_fragments(previous: str, current: str) -> str:
    separator = "" if _should_join_fragments_without_space(previous, current) else " "
    return f"{previous.rstrip()}{separator}{current.lstrip()}"


def _should_join_fragments_without_space(previous: str, current: str) -> bool:
    left = previous.rstrip()[-1:] if previous.rstrip() else ""
    right = current.lstrip()[:1] if current.lstrip() else ""
    if not left or not right:
        return False
    return left in "，、（《“‘" or _is_cjk(left) or _is_cjk(right)


def _is_cjk(char: str) -> bool:
    return "\u3400" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff"


def _parent_groups(
    paragraphs: list[tuple[str, int, int]],
    max_chars: int,
) -> list[list[tuple[str, int, int]]]:
    max_chars = max(max_chars, 1)
    groups: list[list[tuple[str, int, int]]] = []
    current: list[tuple[str, int, int]] = []
    current_len = 0

    for text, page_start, page_end in paragraphs:
        if len(text) > max_chars:
            if current:
                groups.append(current)
                current = []
                current_len = 0
            for part in _sliding_text_chunks(text, max_chars, 0):
                groups.append([(part, page_start, page_end)])
            continue

        separator_len = 2 if current else 0
        if current and current_len + separator_len + len(text) > max_chars:
            groups.append(current)
            current = []
            current_len = 0
            separator_len = 0

        current.append((text, page_start, page_end))
        current_len += separator_len + len(text)

    if current:
        groups.append(current)
    return groups


def _sliding_text_chunks(text: str, size: int, overlap: int) -> list[str]:
    if len(text) <= size:
        return [text]
    chunks = []
    start = 0
    step = max(size - overlap, 1)
    while start < len(text):
        chunks.append(text[start : start + size])
        if start + size >= len(text):
            break
        start += step
    return chunks


def _join_heading_text(heading_path: list[str], *parts: str) -> str:
    body = "\n".join(part for part in parts if part)
    if not heading_path:
        return body
    if not body:
        return "\n".join(heading_path)
    return "\n".join([*heading_path, body])


def _with_table_caption(element: dict[str, Any], caption: str) -> dict[str, Any]:
    if not caption or element.get("caption"):
        return element
    return {**element, "caption": caption}


def _create_table_chunks(
    factory: _ChunkFactory,
    element: dict[str, Any],
    page: int,
    heading_path: list[str],
    *,
    storage_service: StorageService | None,
) -> None:
    rows = element.get("rows") or []
    caption = str(element.get("caption") or "")
    page_start = int(element.get("page_start") or page)
    page_end = int(element.get("page_end") or page_start)
    markdown = _rows_to_markdown(rows)
    table = factory.make(
        object_type="table_object",
        display_text=markdown,
        embedding_text=_join_heading_text(heading_path, caption, markdown),
        page_start=page_start,
        page_end=page_end,
        heading_path=heading_path,
        metadata={
            "caption": caption,
            "bbox": element.get("bbox"),
            "page": page_start,
            "page_start": page_start,
            "page_end": page_end,
            "heading_path": list(heading_path),
            **_table_export_metadata(element),
        },
    )
    table["metadata"].update(
        _export_table_if_requested(
            storage_service,
            factory.project_id,
            table["id"],
            rows,
            markdown,
        )
    )

    schema = "，".join(str(cell) for cell in rows[0]) if rows else ""
    vectors = {
        "title": caption,
        "schema": schema,
        "summary": f"{caption}，共{max(len(rows) - 1, 0)}条记录。",
        "context": _join_heading_text(heading_path, caption, markdown),
    }
    for vector_kind, text in vectors.items():
        factory.make(
            object_type="table_vector",
            display_text=text,
            embedding_text=_join_heading_text(heading_path, text),
            page_start=page_start,
            page_end=page_end,
            heading_path=heading_path,
            target_object_id=table["id"],
            metadata={"vector_kind": vector_kind},
        )


def _export_table_if_requested(
    storage: StorageService | None,
    project_id: str,
    table_id: str,
    rows: list[list[Any]],
    markdown: str,
) -> dict[str, str]:
    if storage is None:
        return {}
    table_dir = storage.tables_dir(project_id)
    table_dir.mkdir(parents=True, exist_ok=True)
    safe_id = storage.safe_filename(table_id)
    markdown_path = table_dir / f"{safe_id}.md"
    json_path = table_dir / f"{safe_id}.json"
    markdown_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(
        json.dumps({"rows": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "table_markdown_path": str(markdown_path),
        "table_json_path": str(json_path),
    }


def _rows_to_markdown(rows: list[list[Any]]) -> str:
    if not rows:
        return ""
    header = [_escape_markdown_cell(cell) for cell in rows[0]]
    separator = ["---"] * len(header)
    body = [[_escape_markdown_cell(cell) for cell in row] for row in rows[1:]]
    return "\n".join(_markdown_row(row) for row in [header, separator, *body])


def _escape_markdown_cell(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _markdown_row(row: list[str]) -> str:
    return "| " + " | ".join(row) + " |"


def _table_export_metadata(element: dict[str, Any]) -> dict[str, Any]:
    metadata = {}
    for key in (
        "table_markdown_path",
        "table_json_path",
        "pages",
        "page_bboxes",
        "continued_table",
    ):
        if element.get(key):
            metadata[key] = element[key]
    return metadata


def _link_figure_captions(
    captions: list[dict[str, Any]],
    figures_by_page: dict[int, list[dict[str, Any]]],
) -> None:
    for caption in captions:
        figures = figures_by_page.get(int(caption["page_start"] or 0), [])
        if not figures:
            continue
        figure = min(
            figures,
            key=lambda candidate: _bbox_distance(
                caption["metadata"].get("bbox"), candidate["metadata"].get("bbox")
            ),
        )
        caption["target_object_id"] = figure["id"]
        caption["metadata"]["target_object_id"] = figure["id"]


def _bbox_distance(
    first: list[float] | None,
    second: list[float] | None,
) -> float:
    if not first or not second or len(first) < 4 or len(second) < 4:
        return 0
    first_x = (float(first[0]) + float(first[2])) / 2
    first_y = (float(first[1]) + float(first[3])) / 2
    second_x = (float(second[0]) + float(second[2])) / 2
    second_y = (float(second[1]) + float(second[3])) / 2
    return (first_x - second_x) ** 2 + (first_y - second_y) ** 2
