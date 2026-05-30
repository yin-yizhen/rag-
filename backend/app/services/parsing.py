from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.services.storage import StorageService


@dataclass
class ParsedElement:
    page: int
    element_type: str
    text: str = ""
    bbox: list[float] | None = None
    rows: list[list[str]] | None = None
    caption: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    file_id: str
    filename: str
    page_count: int
    elements: list[ParsedElement]


def parse_txt(file_id: str, filename: str, text: str) -> ParsedDocument:
    elements = [
        ParsedElement(page=1, element_type="text", text=paragraph.strip())
        for paragraph in text.split("\n\n")
        if paragraph.strip()
    ]
    return ParsedDocument(
        file_id=file_id,
        filename=filename,
        page_count=1,
        elements=elements,
    )


def parse_pdf(
    project_id: str,
    file_id: str,
    filename: str,
    path: str | Path,
    *,
    storage_service: StorageService | None = None,
    extract_tables: bool = True,
) -> ParsedDocument:
    storage = storage_service or StorageService()
    pdf_path = Path(path)
    elements: list[ParsedElement] = []

    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError(
            "PyMuPDF is required to parse PDF files. Install the 'fitz' package "
            "provided by PyMuPDF."
        ) from exc

    table_elements = (
        _extract_pdf_tables(project_id, file_id, pdf_path, storage_service=storage)
        if extract_tables
        else []
    )
    table_bboxes_by_page: dict[int, list[list[float]]] = {}
    for table in table_elements:
        page_bboxes = table.metadata.get("page_bboxes")
        if isinstance(page_bboxes, dict):
            for page, bboxes in page_bboxes.items():
                if isinstance(bboxes, list):
                    table_bboxes_by_page.setdefault(int(page), []).extend(bboxes)
        elif table.bbox:
            table_bboxes_by_page.setdefault(table.page, []).append(table.bbox)

    doc = fitz.open(pdf_path)
    page_count = len(doc)
    try:
        for page_index, page in enumerate(doc, start=1):
            text_blocks: list[ParsedElement] = []
            for block in page.get_text("blocks"):
                if len(block) < 5:
                    continue
                x0, y0, x1, y1, text = block[:5]
                text = _restore_pdf_text_block(str(text).strip())
                bbox = [float(x0), float(y0), float(x1), float(y1)]
                if text:
                    if _bbox_overlaps_any_table(bbox, table_bboxes_by_page.get(page_index, [])):
                        continue
                    text_blocks.append(
                        ParsedElement(
                            page=page_index,
                            element_type="text",
                            text=text,
                            bbox=bbox,
                        )
                    )
            elements.extend(_restore_pdf_text_elements(text_blocks))

            for image_index, image in enumerate(page.get_images(full=True), start=1):
                bbox = None
                try:
                    rects = page.get_image_rects(image[0])
                    if rects:
                        rect = rects[0]
                        bbox = [rect.x0, rect.y0, rect.x1, rect.y1]
                except Exception:
                    bbox = None

                image_path = storage.figure_path(
                    project_id, file_id, page_index, image_index
                )
                image_exported = False
                image_placeholder = True
                try:
                    image_data = doc.extract_image(image[0]).get("image")
                    if image_data:
                        image_path.write_bytes(image_data)
                        image_exported = True
                        image_placeholder = False
                except Exception:
                    image_exported = False
                    image_placeholder = True
                elements.append(
                    ParsedElement(
                        page=page_index,
                        element_type="image",
                        bbox=bbox,
                        metadata={
                            "image_path": str(image_path),
                            "image_exported": image_exported,
                            "image_placeholder": image_placeholder,
                        },
                    )
                )
    finally:
        doc.close()

    elements.extend(table_elements)

    return ParsedDocument(
        file_id=file_id,
        filename=filename,
        page_count=page_count,
        elements=sorted(elements, key=lambda item: (item.page, (item.bbox or [0, 0])[1])),
    )


def _extract_pdf_tables(
    project_id: str,
    file_id: str,
    pdf_path: Path,
    *,
    storage_service: StorageService,
) -> list[ParsedElement]:
    try:
        import pdfplumber
    except ImportError:
        return []

    table_records: list[dict[str, Any]] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_index, page in enumerate(pdf.pages, start=1):
            for table_record in _pdfplumber_table_records(page):
                table_record["page"] = page_index
                table_record["page_height"] = float(page.height)
                table_records.append(table_record)

    tables: list[ParsedElement] = []
    for table_index, table_record in enumerate(_merge_continued_tables(table_records), start=1):
                rows = table_record["rows"]
                normalized_rows = [
                    ["" if cell is None else str(cell) for cell in row]
                    for row in rows
                    if row
                ]
                if not normalized_rows:
                    continue

                page_index = int(table_record["page_start"])
                table_id = f"{file_id}_p{page_index}_t{table_index}"
                markdown_path, json_path = _table_export_paths(
                    storage_service, project_id, table_id
                )
                markdown_path.write_text(_rows_to_markdown(normalized_rows), encoding="utf-8")
                json_path.write_text(
                    json.dumps(
                        {
                            "rows": normalized_rows,
                            "page_start": table_record["page_start"],
                            "page_end": table_record["page_end"],
                            "pages": table_record["pages"],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                tables.append(
                    ParsedElement(
                        page=page_index,
                        element_type="table",
                        bbox=table_record.get("bbox"),
                        rows=normalized_rows,
                        metadata={
                            "table_markdown_path": str(markdown_path),
                            "table_json_path": str(json_path),
                            "page_start": table_record["page_start"],
                            "page_end": table_record["page_end"],
                            "pages": table_record["pages"],
                            "page_bboxes": table_record["page_bboxes"],
                            "continued_table": len(table_record["pages"]) > 1,
                        },
                    )
                )
    return tables


def _restore_pdf_text_elements(elements: list[ParsedElement]) -> list[ParsedElement]:
    lines = sorted(elements, key=lambda item: ((item.bbox or [0, 0])[1], (item.bbox or [0, 0])[0]))
    restored: list[ParsedElement] = []
    current: list[ParsedElement] = []
    for line in lines:
        if current and _starts_new_pdf_paragraph(current, line):
            restored.append(_merge_pdf_text_lines(current))
            current = []
        current.append(line)
    if current:
        restored.append(_merge_pdf_text_lines(current))
    return restored


def _starts_new_pdf_paragraph(current: list[ParsedElement], line: ParsedElement) -> bool:
    previous = current[-1]
    previous_text = previous.text.strip()
    line_text = line.text.strip()
    if not previous_text or not line_text:
        return True
    if _looks_like_standalone_heading(previous_text) or _looks_like_standalone_heading(line_text):
        return True
    if _looks_like_table_or_figure_caption(previous_text) or _looks_like_table_or_figure_caption(line_text):
        return True
    if _looks_like_page_number(previous_text) or _looks_like_page_number(line_text):
        return True

    previous_bbox = previous.bbox or [0, 0, 0, 0]
    line_bbox = line.bbox or [0, 0, 0, 0]
    previous_height = max(float(previous_bbox[3]) - float(previous_bbox[1]), 1.0)
    vertical_gap = float(line_bbox[1]) - float(previous_bbox[3])
    if vertical_gap > previous_height * 1.35:
        return True

    previous_x0 = float(previous_bbox[0])
    line_x0 = float(line_bbox[0])
    previous_x1 = float(previous_bbox[2])
    line_x1 = float(line_bbox[2])
    if abs(line_x0 - previous_x0) > 180 and abs(line_x1 - previous_x1) > 180:
        return True
    return False


def _merge_pdf_text_lines(lines: list[ParsedElement]) -> ParsedElement:
    if len(lines) == 1:
        return lines[0]
    text = _join_pdf_soft_wrapped_lines([line.text for line in lines])
    bboxes = [line.bbox for line in lines if line.bbox]
    bbox = _union_bboxes(bboxes) if bboxes else None
    return ParsedElement(
        page=lines[0].page,
        element_type="text",
        text=text,
        bbox=bbox,
    )


def _restore_pdf_text_block(text: str) -> str:
    paragraphs = [
        _restore_pdf_paragraph(part)
        for part in re.split(r"\n\s*\n", text.strip())
        if part.strip()
    ]
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)


def _restore_pdf_paragraph(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    if len(lines) == 1:
        return lines[0]

    if _looks_like_standalone_heading(lines[0]):
        body = _join_pdf_soft_wrapped_lines(lines[1:])
        return f"{lines[0]}\n{body}" if body else lines[0]
    return _join_pdf_soft_wrapped_lines(lines)


def _join_pdf_soft_wrapped_lines(lines: list[str]) -> str:
    if not lines:
        return ""
    restored = lines[0]
    for line in lines[1:]:
        separator = "" if _should_join_without_space(restored, line) else " "
        restored = f"{restored}{separator}{line}"
    return restored


def _should_join_without_space(left: str, right: str) -> bool:
    left_char = left[-1:] if left else ""
    right_char = right[:1] if right else ""
    if not left_char or not right_char:
        return False
    if left_char in "，、（《“‘":
        return True
    if _is_cjk(left_char) or _is_cjk(right_char):
        return True
    return False


def _is_cjk(char: str) -> bool:
    return "\u3400" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff"


def _looks_like_standalone_heading(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) > 40:
        return False
    return bool(
        re.match(r"^第[一二三四五六七八九十百千万\d]+[章节篇]\s*.+", stripped)
        or re.match(r"^[一二三四五六七八九十]+、\s*.+", stripped)
        or re.match(r"^\d{1,2}(?:\.\d{1,2})+\s+.+", stripped)
    )


def _looks_like_table_or_figure_caption(line: str) -> bool:
    return bool(re.match(r"^(?:表|图|Table|Figure)\s*\d+", line.strip(), re.IGNORECASE))


def _looks_like_page_number(line: str) -> bool:
    return bool(re.match(r"^\d+$", line.strip()))


def _merge_continued_tables(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for record in records:
        normalized = {
            **record,
            "page_start": int(record["page"]),
            "page_end": int(record["page"]),
            "pages": [int(record["page"])],
            "bboxes": [record["bbox"]] if record.get("bbox") else [],
            "page_bboxes": {
                int(record["page"]): [record["bbox"]]
            }
            if record.get("bbox")
            else {},
        }
        if merged and _should_merge_table_records(merged[-1], normalized):
            previous = merged[-1]
            previous["rows"] = _append_continued_rows(previous["rows"], normalized["rows"])
            previous["page_end"] = normalized["page_end"]
            previous["pages"].extend(normalized["pages"])
            previous["bboxes"].extend(normalized["bboxes"])
            for page, bboxes in normalized["page_bboxes"].items():
                previous["page_bboxes"].setdefault(page, []).extend(bboxes)
            previous["bbox"] = _union_bboxes(previous["bboxes"])
            continue
        merged.append(normalized)
    return merged


def _should_merge_table_records(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    if int(current["page_start"]) != int(previous["page_end"]) + 1:
        return False
    if _max_row_width(previous["rows"]) != _max_row_width(current["rows"]):
        return False

    previous_bbox = _last_bbox(previous)
    current_bbox = _first_bbox(current)
    if not previous_bbox or not current_bbox:
        return False

    previous_height = float(previous.get("page_height") or 0)
    current_height = float(current.get("page_height") or previous_height or 0)
    if previous_height <= 0 or current_height <= 0:
        return False

    previous_near_bottom = float(previous_bbox[3]) >= previous_height * 0.82
    current_near_top = float(current_bbox[1]) <= current_height * 0.25
    return previous_near_bottom and current_near_top


def _append_continued_rows(
    previous_rows: list[list[Any]], current_rows: list[list[Any]]
) -> list[list[Any]]:
    if not previous_rows:
        return current_rows
    if not current_rows:
        return previous_rows
    if _normalized_row(previous_rows[0]) == _normalized_row(current_rows[0]):
        return [*previous_rows, *current_rows[1:]]
    return [*previous_rows, *current_rows]


def _normalized_row(row: list[Any]) -> list[str]:
    return [" ".join(str(cell).split()) for cell in row]


def _max_row_width(rows: list[list[Any]]) -> int:
    return max((len(row) for row in rows), default=0)


def _first_bbox(record: dict[str, Any]) -> list[float] | None:
    bboxes = record.get("bboxes") or []
    return bboxes[0] if bboxes else record.get("bbox")


def _last_bbox(record: dict[str, Any]) -> list[float] | None:
    bboxes = record.get("bboxes") or []
    return bboxes[-1] if bboxes else record.get("bbox")


def _union_bboxes(bboxes: list[list[float]]) -> list[float] | None:
    if not bboxes:
        return None
    return [
        min(float(bbox[0]) for bbox in bboxes),
        min(float(bbox[1]) for bbox in bboxes),
        max(float(bbox[2]) for bbox in bboxes),
        max(float(bbox[3]) for bbox in bboxes),
    ]


def _pdfplumber_table_records(page: Any) -> list[dict[str, Any]]:
    if hasattr(page, "find_tables"):
        records = []
        for table in page.find_tables() or []:
            rows = table.extract()
            if rows:
                records.append({"rows": rows, "bbox": list(table.bbox)})
        if records:
            return records

    return [{"rows": rows, "bbox": None} for rows in (page.extract_tables() or [])]


def _bbox_overlaps_any_table(
    bbox: list[float], table_bboxes: list[list[float]]
) -> bool:
    return any(_bbox_overlap_ratio(bbox, table_bbox) >= 0.6 for table_bbox in table_bboxes)


def _bbox_overlap_ratio(first: list[float], second: list[float]) -> float:
    if len(first) < 4 or len(second) < 4:
        return 0.0
    left = max(float(first[0]), float(second[0]))
    top = max(float(first[1]), float(second[1]))
    right = min(float(first[2]), float(second[2]))
    bottom = min(float(first[3]), float(second[3]))
    if right <= left or bottom <= top:
        return 0.0
    overlap_area = (right - left) * (bottom - top)
    first_area = max((float(first[2]) - float(first[0])) * (float(first[3]) - float(first[1])), 1.0)
    return overlap_area / first_area


def _table_export_paths(
    storage: StorageService, project_id: str, table_id: str
) -> tuple[Path, Path]:
    table_dir = storage.tables_dir(project_id)
    table_dir.mkdir(parents=True, exist_ok=True)
    safe_id = storage.safe_filename(table_id)
    return table_dir / f"{safe_id}.md", table_dir / f"{safe_id}.json"


def _rows_to_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    header = [_escape_markdown_cell(cell) for cell in rows[0]]
    separator = ["---"] * len(header)
    body = [[_escape_markdown_cell(cell) for cell in row] for row in rows[1:]]
    return "\n".join(
        _markdown_row(row) for row in [header, separator, *body]
    )


def _escape_markdown_cell(value: Any) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "<br>")
    )


def _markdown_row(row: list[str]) -> str:
    return "| " + " | ".join(str(cell) for cell in row) + " |"
