from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from statistics import mean
from typing import Any, Callable, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app import repositories
from app.config import RagSettings, load_settings
from app.models import KnowledgeObject
from app.services.embeddings import EmbeddingClient
from app.services.vector_store import QdrantVectorStore


CHILD_TEXT_TYPES = {"paragraph_chunk", "child_chunk"}
TABLE_TYPES = {"table_object", "table_vector"}
NARRATIVE_QUERY_TERMS = ("问题", "不足", "原因", "建议", "措施", "结论", "情况")
TABLE_QUERY_TERMS = ("表", "表格", "数量", "多少", "统计", "数据", "对照", "排名", "进度")
KEYWORD_SEARCH_OBJECT_TYPES = {
    "paragraph_chunk",
    "child_chunk",
    "table_object",
    "figure_caption",
}
MIN_RAW_VECTOR_SCORE = 0.12
MIN_FINAL_EVIDENCE_SCORE = 0.2
MIN_KEYWORD_ONLY_SCORE = 0.45
MIN_NEIGHBOR_EXPANSION_SCORE = 0.55
KEYWORD_BASE_SCORE = 0.35
KEYWORD_DB_CANDIDATE_LIMIT = 40
KEYWORD_HIT_LIMIT = 8
GENERIC_QUERY_TERMS = {
    "什么",
    "哪些",
    "如何",
    "情况",
    "结果",
    "问题",
    "存在",
    "方面",
    "是否",
    "有没有",
    "哪里",
    "怎么",
    "多少",
    "是什么",
    "进行",
    "体现",
    "报告",
}
SPLIT_PATTERN = re.compile(r"[，。！？；：、,.;:!?()\[\]（）【】\s]+|和|及|与")
ADMIN_TERM_PATTERN = re.compile(r"[\u4e00-\u9fff]{1,6}?[县区市镇乡村]")
TABLE_REF_PATTERN = re.compile(r"表\s*\d+")
FIGURE_QUERY_TERMS = ("图", "图件", "图片", "示意图", "figure", "Figure")
QUERY_STOP_PHRASES = (
    "是什么",
    "有哪些",
    "哪些",
    "什么",
    "如何",
    "情况",
    "结果",
    "问题",
    "方面",
    "存在",
    "体现",
    "核查",
    "评估",
    "报告",
    "里",
)
QUERY_FILLER_PHRASES = ("这些", "这个", "那个", "都", "吗", "呢", "啊", "的")
WEAK_KEYWORD_TERMS = {
    "村庄",
    "规划",
    "编制",
    "工作",
    "项目",
    "材料",
    "资料",
    "文件",
    "启动",
    "上报",
    "进度",
    "要求",
    "阶段",
    "管理",
    "成果",
    "流程",
    "质量",
}


@dataclass(frozen=True)
class RawHit:
    object_id: int
    score: float
    payload: dict[str, Any] = field(default_factory=dict)
    target_object_id: int | None = None
    parent_id: int | None = None
    object_type: str | None = None
    vector_type: str | None = None


@dataclass(frozen=True)
class GroupedResult:
    group_key: str
    object_id: int
    hits: list[RawHit]
    max_score: float
    average_score: float
    hit_count: int
    metadata_bonus: float
    final_score: float
    caption: str | None = None


@dataclass(frozen=True)
class ContextItem:
    object_id: int
    object_type: str
    display_text: str
    page_start: int | None = None
    page_end: int | None = None
    heading_path: list[str] = field(default_factory=list)
    file_name: str | None = None
    caption: str | None = None
    score: float = 0.0


@dataclass(frozen=True)
class Source:
    object_id: int
    file_id: int | None = None
    file_name: str | None = None
    display_text: str | None = None
    page: int | None = None
    page_start: int | None = None
    page_end: int | None = None
    heading_path: list[str] = field(default_factory=list)
    object_type: str | None = None
    caption: str | None = None


@dataclass(frozen=True)
class RetrievalResult:
    raw_hits: list[RawHit]
    grouped_results: list[GroupedResult]
    final_contexts: list[ContextItem]
    sources: list[Source]


MetadataBonusFn = Callable[[KnowledgeObject, GroupedResult], float]


def _run_async(awaitable: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(awaitable)
    raise RuntimeError("RetrievalService.retrieve cannot run inside an active event loop")


def _maybe_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class RetrievalService:
    def __init__(
        self,
        *,
        session: Session,
        embedding_client: Any | None = None,
        vector_store: Any | None = None,
        rag_settings: RagSettings | None = None,
        metadata_bonus_fn: Callable[[KnowledgeObject, GroupedResult], float] | None = None,
    ) -> None:
        self.session = session
        self.embedding_client = embedding_client
        self.vector_store = vector_store
        self.rag_settings = rag_settings
        self.metadata_bonus_fn = metadata_bonus_fn or self._default_metadata_bonus

    def retrieve(self, project_id: str, question: str) -> RetrievalResult:
        dependencies = self._dependencies()
        vector = self._embed_question(dependencies["embedding_client"], question)
        hits = dependencies["vector_store"].search(
            project_id=project_id,
            query_vector=vector,
            top_k=dependencies["rag_settings"].retrieval_top_k,
        )
        vector_hits = [
            hit
            for hit in (self._normalize_hit(hit) for hit in hits)
            if hit.score >= MIN_RAW_VECTOR_SCORE
        ]
        keyword_hits = self._keyword_hits(
            project_id=project_id,
            question=question,
            limit=dependencies["rag_settings"].retrieval_top_k,
        )
        raw_hits = self._merge_raw_hits(vector_hits, keyword_hits)
        hit_objects = self._load_hit_objects(project_id, raw_hits)
        grouped = self._group_hits(raw_hits, hit_objects)
        grouped_objects = self._load_group_objects(project_id, grouped)
        grouped = self._rank_groups(grouped, grouped_objects, question=question)
        grouped = self._filter_low_evidence_groups(grouped)
        contexts, sources = self._build_contexts_and_sources(
            project_id=project_id,
            grouped_results=grouped,
            final_top_k=dependencies["rag_settings"].final_top_k,
            question=question,
        )
        return RetrievalResult(
            raw_hits=raw_hits,
            grouped_results=grouped,
            final_contexts=contexts,
            sources=sources,
        )

    def _dependencies(self) -> dict[str, Any]:
        if (
            self.embedding_client is not None
            and self.vector_store is not None
            and self.rag_settings is not None
        ):
            return {
                "embedding_client": self.embedding_client,
                "vector_store": self.vector_store,
                "rag_settings": self.rag_settings,
            }

        settings = load_settings()
        embedding_client = self.embedding_client or EmbeddingClient(
            base_url=settings.llm.embedding_base_url,
            model=settings.llm.embedding_model,
            api_key=settings.llm.embedding_api_key,
            dimension=settings.llm.embedding_dimension,
        )
        vector_store = self.vector_store or QdrantVectorStore(
            url=settings.qdrant.url,
            collection_name=settings.qdrant.collection,
        )
        return {
            "embedding_client": embedding_client,
            "vector_store": vector_store,
            "rag_settings": self.rag_settings or settings.rag,
        }

    def _embed_question(self, embedding_client: Any, question: str) -> list[float]:
        result = embedding_client.embed_texts([question])
        if hasattr(result, "__await__"):
            result = _run_async(result)
        if not result:
            raise RuntimeError("embedding client returned no vectors")
        return list(result[0])

    def _normalize_hit(self, hit: Any) -> RawHit:
        payload = dict(self._hit_value(hit, "payload") or {})
        object_id = _maybe_int(payload.get("object_id"))
        if object_id is None:
            object_id = _maybe_int(self._hit_value(hit, "id"))
        if object_id is None:
            raise ValueError("vector hit missing object_id")

        score = float(self._hit_value(hit, "score"))
        return RawHit(
            object_id=object_id,
            score=score,
            payload=payload,
            target_object_id=_maybe_int(payload.get("target_object_id")),
            parent_id=_maybe_int(payload.get("parent_id")),
            object_type=payload.get("object_type"),
            vector_type=payload.get("vector_type"),
        )

    def _keyword_hits(
        self, *, project_id: str, question: str, limit: int
    ) -> list[RawHit]:
        terms = self._query_terms(question)
        objects = repositories.search_project_objects_by_terms(
            self.session,
            int(project_id),
            terms,
            object_types=self._keyword_object_types(question),
            limit=KEYWORD_DB_CANDIDATE_LIMIT,
        )
        hits = []
        for obj in objects:
            score = self._keyword_score(question, terms, obj)
            if score <= 0:
                continue
            hits.append(
                RawHit(
                    object_id=obj.id,
                    score=score,
                    payload={
                        "object_id": str(obj.id),
                        "target_object_id": str(obj.target_object_id)
                        if obj.target_object_id is not None
                        else None,
                        "parent_id": str(obj.parent_id)
                        if obj.parent_id is not None
                        else None,
                        "object_type": obj.object_type,
                        "page_start": obj.page_start,
                        "page_end": obj.page_end,
                        "heading_path": list(obj.heading_path or []),
                        "vector_type": "keyword",
                    },
                    target_object_id=obj.target_object_id,
                    parent_id=obj.parent_id,
                    object_type=obj.object_type,
                    vector_type="keyword",
                )
            )
        keyword_limit = min(max(limit, 6), KEYWORD_HIT_LIMIT)
        return sorted(hits, key=lambda hit: hit.score, reverse=True)[:keyword_limit]

    def _keyword_object_types(self, question: str) -> set[str]:
        object_types = {"paragraph_chunk", "child_chunk"}
        if any(term in question for term in TABLE_QUERY_TERMS) or TABLE_REF_PATTERN.search(
            question
        ):
            object_types.add("table_object")
        if any(term in question for term in FIGURE_QUERY_TERMS):
            object_types.add("figure_caption")
        return object_types

    def _merge_raw_hits(
        self, vector_hits: list[RawHit], keyword_hits: list[RawHit]
    ) -> list[RawHit]:
        merged: list[RawHit] = []
        seen: set[tuple[int, int | None, int | None]] = set()
        for hit in [*vector_hits, *keyword_hits]:
            key = (hit.object_id, hit.target_object_id, hit.parent_id)
            if key in seen:
                continue
            seen.add(key)
            merged.append(hit)
        return merged

    def _hit_value(self, hit: Any, key: str) -> Any:
        if isinstance(hit, dict):
            return hit.get(key)
        return getattr(hit, key, None)

    def _load_hit_objects(
        self, project_id: str, raw_hits: Iterable[RawHit]
    ) -> dict[int, KnowledgeObject]:
        object_ids = {hit.object_id for hit in raw_hits}
        if not object_ids:
            return {}
        rows = self.session.scalars(
            select(KnowledgeObject)
            .where(KnowledgeObject.project_id == int(project_id))
            .where(KnowledgeObject.id.in_(object_ids))
        )
        return {obj.id: obj for obj in rows}

    def _group_hits(
        self, raw_hits: list[RawHit], hit_objects: dict[int, KnowledgeObject]
    ) -> list[GroupedResult]:
        buckets: dict[tuple[str, int], list[RawHit]] = {}
        for hit in raw_hits:
            obj = hit_objects.get(hit.object_id)
            target_object_id = hit.target_object_id or (
                obj.target_object_id if obj is not None else None
            )
            parent_id = hit.parent_id or (obj.parent_id if obj is not None else None)
            object_type = hit.object_type or (obj.object_type if obj is not None else None)

            if object_type in {"table_vector", "figure_caption"} and target_object_id is not None:
                key = ("target", target_object_id)
            elif parent_id is not None:
                key = ("parent", parent_id)
            else:
                key = ("self", hit.object_id)
            buckets.setdefault(key, []).append(hit)

        grouped: list[GroupedResult] = []
        for (kind, object_id), hits in buckets.items():
            scores = [hit.score for hit in hits]
            group = GroupedResult(
                group_key=f"{kind}:{object_id}",
                object_id=object_id,
                hits=hits,
                max_score=max(scores),
                average_score=mean(scores),
                hit_count=len(hits),
                caption=self._group_caption(hits, hit_objects),
                metadata_bonus=0.0,
                final_score=0.0,
            )
            grouped.append(group)

        return grouped

    def _load_group_objects(
        self, project_id: str, grouped_results: Iterable[GroupedResult]
    ) -> dict[int, KnowledgeObject]:
        object_ids = {group.object_id for group in grouped_results}
        if not object_ids:
            return {}
        rows = self.session.scalars(
            select(KnowledgeObject)
            .where(KnowledgeObject.project_id == int(project_id))
            .where(KnowledgeObject.id.in_(object_ids))
        )
        return {obj.id: obj for obj in rows}

    def _rank_groups(
        self,
        grouped_results: list[GroupedResult],
        grouped_objects: dict[int, KnowledgeObject],
        *,
        question: str,
    ) -> list[GroupedResult]:
        ranked = [
            self._apply_metadata_bonus(
                group,
                grouped_objects.get(group.object_id),
                question=question,
            )
            for group in grouped_results
        ]
        return sorted(
            ranked,
            key=lambda group: (
                group.final_score,
                group.max_score,
                group.average_score,
                group.hit_count,
            ),
            reverse=True,
        )

    def _apply_metadata_bonus(
        self,
        group: GroupedResult,
        obj: KnowledgeObject | None,
        *,
        question: str,
    ) -> GroupedResult:
        bonus = self.metadata_bonus_fn(obj, group) if obj is not None else 0.0
        if obj is not None:
            bonus += self._query_relevance_bonus(question, obj)
        final_score = (
            group.max_score
            + group.average_score * 0.1
            + min(group.hit_count - 1, 3) * 0.05
            + bonus
        )
        return GroupedResult(
            group_key=group.group_key,
            object_id=group.object_id,
            hits=group.hits,
            max_score=group.max_score,
            average_score=group.average_score,
            hit_count=group.hit_count,
            caption=group.caption,
            metadata_bonus=bonus,
            final_score=final_score,
        )

    def _query_relevance_bonus(self, question: str, obj: KnowledgeObject) -> float:
        bonus = 0.0
        heading_text = " > ".join(obj.heading_path or [])
        text = f"{heading_text}\n{obj.display_text or ''}\n{obj.embedding_text or ''}"
        asks_narrative = any(term in question for term in NARRATIVE_QUERY_TERMS)
        asks_table = any(term in question for term in TABLE_QUERY_TERMS)
        query_terms = self._query_terms(question)
        meaningful_terms = [
            term for term in query_terms if term not in GENERIC_QUERY_TERMS
        ]
        matched_terms = [term for term in meaningful_terms if term in text]
        heading_matches = [term for term in meaningful_terms if term in heading_text]

        if "问题" in question and any(
            marker in heading_text for marker in ("存在问题", "问题及建议", "主要问题")
        ):
            bonus += 0.24
        if "建议" in question and "建议" in heading_text:
            bonus += 0.12
        if "结论" in question and "结论" in heading_text:
            bonus += 0.12

        if asks_narrative and obj.object_type in {"parent_chunk", *CHILD_TEXT_TYPES}:
            bonus += 0.04
        if asks_narrative and obj.object_type in TABLE_TYPES and not asks_table:
            bonus -= 0.22
        if asks_table and obj.object_type in TABLE_TYPES:
            bonus += 0.06

        if matched_terms:
            bonus += min(len(set(matched_terms)) * 0.06, 0.36)
        if heading_matches:
            bonus += min(len(set(heading_matches)) * 0.08, 0.24)
        if self._best_phrase_length(question, text) >= 4:
            bonus += 0.16
        if self._best_phrase_length(question, heading_text) >= 4:
            bonus += 0.12
        if (
            "问题" in question
            and any(marker in heading_text for marker in ("存在问题", "问题及建议"))
            and meaningful_terms
            and not matched_terms
        ):
            bonus -= 0.28
        if asks_narrative and obj.object_type == "parent_chunk" and matched_terms:
            bonus -= 0.04
        return bonus

    def _keyword_score(
        self, question: str, query_terms: list[str], obj: KnowledgeObject
    ) -> float:
        text = f"{' > '.join(obj.heading_path or [])}\n{obj.display_text or ''}\n{obj.embedding_text or ''}"
        meaningful_terms = [
            term for term in query_terms if term not in GENERIC_QUERY_TERMS
        ]
        matched_terms = [term for term in meaningful_terms if term in text]
        strong_matches = [term for term in matched_terms if self._is_strong_term(term)]
        distinct_matches = set(matched_terms)
        phrase_length = self._best_phrase_length(question, text)
        if not strong_matches and len(distinct_matches) < 2 and phrase_length < 4:
            return 0.0

        score = (
            KEYWORD_BASE_SCORE
            + min(len(set(strong_matches)) * 0.06, 0.18)
            + min(len(distinct_matches) * 0.025, 0.08)
        )
        if phrase_length >= 4:
            score += 0.12
        if phrase_length >= 8:
            score += 0.08
        if obj.object_type == "table_object" and any(
            term in question for term in TABLE_QUERY_TERMS
        ):
            score += 0.08
        if obj.object_type in CHILD_TEXT_TYPES and any(
            term in question for term in NARRATIVE_QUERY_TERMS
        ):
            score += 0.05
        if obj.object_type == "parent_chunk":
            score -= 0.04
        return min(score, 0.92)

    def _query_terms(self, question: str) -> list[str]:
        normalized = re.sub(r"\s+", "", question.strip())
        protected_terms = [
            term.replace(" ", "")
            for term in TABLE_REF_PATTERN.findall(normalized)
        ]
        protected_terms.extend(ADMIN_TERM_PATTERN.findall(normalized))
        split_ready = normalized
        for term in protected_terms:
            split_ready = split_ready.replace(term, " ")
        for phrase in QUERY_STOP_PHRASES:
            split_ready = split_ready.replace(phrase, " ")
        for phrase in QUERY_FILLER_PHRASES:
            split_ready = split_ready.replace(phrase, " ")
        raw_terms = [
            term.strip()
            for term in SPLIT_PATTERN.split(split_ready)
            if len(term.strip()) >= 2
        ]
        terms: list[str] = [term for term in protected_terms if len(term) >= 2]
        for term in raw_terms:
            if term in GENERIC_QUERY_TERMS or term in WEAK_KEYWORD_TERMS:
                continue
            if 4 <= len(term) <= 12:
                terms.append(term)
            elif 2 <= len(term) <= 3 and not self._is_weak_query_term(term):
                terms.append(term)
        deduped: list[str] = []
        seen: set[str] = set()
        for term in sorted(terms, key=len, reverse=True):
            if term in seen:
                continue
            seen.add(term)
            deduped.append(term)
        return deduped[:24]

    def _is_weak_query_term(self, term: str) -> bool:
        return term in GENERIC_QUERY_TERMS or term in WEAK_KEYWORD_TERMS

    def _is_strong_term(self, term: str) -> bool:
        if TABLE_REF_PATTERN.fullmatch(term):
            return True
        if ADMIN_TERM_PATTERN.fullmatch(term):
            return True
        return len(term) >= 4

    def _best_phrase_length(self, question: str, text: str) -> int:
        compact_question = re.sub(r"\s+", "", question)
        compact_text = re.sub(r"\s+", "", text)
        best = 0
        for size in range(min(12, len(compact_question)), 3, -1):
            for index in range(0, len(compact_question) - size + 1):
                phrase = compact_question[index : index + size]
                if phrase in compact_text:
                    return size
                best = max(best, 0)
        return best

    def _filter_low_evidence_groups(
        self, grouped_results: list[GroupedResult]
    ) -> list[GroupedResult]:
        return [
            group
            for group in grouped_results
            if group.final_score >= MIN_FINAL_EVIDENCE_SCORE
            and (
                not self._is_keyword_only_group(group)
                or group.final_score >= MIN_KEYWORD_ONLY_SCORE
            )
        ]

    def _is_keyword_only_group(self, group: GroupedResult) -> bool:
        return bool(group.hits) and all(hit.vector_type == "keyword" for hit in group.hits)

    def _build_contexts_and_sources(
        self,
        *,
        project_id: str,
        grouped_results: list[GroupedResult],
        final_top_k: int,
        question: str,
    ) -> tuple[list[ContextItem], list[Source]]:
        object_ids = {group.object_id for group in grouped_results}
        for group in grouped_results:
            object_ids.update(self._context_object_ids(group))
        if not object_ids:
            return [], []

        rows = self.session.scalars(
            select(KnowledgeObject)
            .options(joinedload(KnowledgeObject.file))
            .where(KnowledgeObject.project_id == int(project_id))
            .where(KnowledgeObject.id.in_(object_ids))
        )
        objects = {obj.id: obj for obj in rows}
        contexts: list[ContextItem] = []
        sources: list[Source] = []
        seen_context_ids: set[int] = set()
        for group in grouped_results:
            if len(contexts) >= final_top_k:
                break
            if objects.get(group.object_id) is None:
                continue
            for context_object_id in self._context_object_ids(group):
                if len(contexts) >= final_top_k:
                    break
                obj = objects.get(context_object_id)
                if obj is None or obj.id in seen_context_ids:
                    continue
                self._append_context_and_source(
                    contexts,
                    sources,
                    obj=obj,
                    score=group.final_score,
                    caption=self._caption(obj, fallback=group.caption),
                    seen_context_ids=seen_context_ids,
                )
                for neighbor in self._neighbor_contexts(
                    project_id=project_id,
                    obj=obj,
                    question=question,
                    remaining=final_top_k - len(contexts),
                    score=group.final_score,
                ):
                    if neighbor.id in seen_context_ids:
                        continue
                    self._append_context_and_source(
                        contexts,
                        sources,
                        obj=neighbor,
                        score=group.final_score,
                        caption=self._caption(neighbor, fallback=None),
                        seen_context_ids=seen_context_ids,
                    )
                    if len(contexts) >= final_top_k:
                        break
        return contexts, sources

    def _append_context_and_source(
        self,
        contexts: list[ContextItem],
        sources: list[Source],
        *,
        obj: KnowledgeObject,
        score: float,
        caption: str | None,
        seen_context_ids: set[int],
    ) -> None:
        file_name = obj.file.filename if obj.file is not None else None
        seen_context_ids.add(obj.id)
        contexts.append(
            ContextItem(
                object_id=obj.id,
                object_type=obj.object_type,
                display_text=obj.display_text,
                page_start=obj.page_start,
                page_end=obj.page_end,
                heading_path=list(obj.heading_path or []),
                file_name=file_name,
                caption=caption,
                score=score,
            )
        )
        sources.append(
            Source(
                object_id=obj.id,
                file_id=obj.file_id,
                file_name=file_name,
                display_text=obj.display_text,
                page=obj.page_start,
                page_start=obj.page_start,
                page_end=obj.page_end,
                heading_path=list(obj.heading_path or []),
                object_type=obj.object_type,
                caption=caption,
            )
        )

    def _neighbor_contexts(
        self,
        *,
        project_id: str,
        obj: KnowledgeObject,
        question: str,
        remaining: int,
        score: float,
    ) -> list[KnowledgeObject]:
        if (
            remaining <= 0
            or score < MIN_NEIGHBOR_EXPANSION_SCORE
            or not self._should_expand_neighbors(question)
        ):
            return []
        return repositories.list_neighbor_evidence_objects(
            self.session,
            int(project_id),
            obj,
            limit=min(remaining, 2),
        )

    def _should_expand_neighbors(self, question: str) -> bool:
        return any(
            term in question
            for term in (
                "情况",
                "结果",
                "统计",
                "表",
                "数据",
                "数量",
                "多少",
                "是什么",
                "如何",
            )
        )

    def _context_object_ids(self, group: GroupedResult) -> list[int]:
        if group.group_key.startswith("parent:"):
            object_ids: list[int] = []
            seen: set[int] = set()
            for hit in sorted(group.hits, key=self._source_order_key):
                if hit.object_type in CHILD_TEXT_TYPES and hit.object_id not in seen:
                    object_ids.append(hit.object_id)
                    seen.add(hit.object_id)
            if object_ids:
                return object_ids
        return [group.object_id]

    def _source_order_key(self, hit: RawHit) -> tuple[int, int, int]:
        page_start = _maybe_int(hit.payload.get("page_start"))
        page_end = _maybe_int(hit.payload.get("page_end"))
        return (
            page_start if page_start is not None else 999999,
            page_end if page_end is not None else 999999,
            hit.object_id,
        )

    def _caption(self, obj: KnowledgeObject, fallback: str | None) -> str | None:
        metadata = obj.object_metadata or {}
        caption = metadata.get("caption")
        if caption:
            return str(caption)
        if obj.object_type in {"figure_caption", "table_object"}:
            return obj.display_text
        return fallback

    def _group_caption(
        self, hits: Iterable[RawHit], hit_objects: dict[int, KnowledgeObject]
    ) -> str | None:
        ordered_hits = sorted(hits, key=lambda hit: hit.score, reverse=True)
        for hit in ordered_hits:
            obj = hit_objects.get(hit.object_id)
            if obj is None:
                continue
            metadata = obj.object_metadata or {}
            caption = metadata.get("caption")
            if caption:
                return str(caption)
            if obj.object_type in {"figure_caption", "table_object"}:
                return obj.display_text
        return None

    def _default_metadata_bonus(
        self, obj: KnowledgeObject, group: GroupedResult
    ) -> float:
        metadata = obj.object_metadata or {}
        bonus = 0.0
        if metadata.get("caption"):
            bonus += 0.03
        if obj.heading_path:
            bonus += 0.02
        if obj.object_type in {"table_object", "figure_object"}:
            bonus += 0.02
        return bonus


def retrieve(
    project_id: str,
    question: str,
    *,
    session: Session,
    embedding_client: Any | None = None,
    vector_store: Any | None = None,
    rag_settings: RagSettings | None = None,
    metadata_bonus_fn: Callable[[KnowledgeObject, GroupedResult], float] | None = None,
) -> RetrievalResult:
    service = RetrievalService(
        session=session,
        embedding_client=embedding_client,
        vector_store=vector_store,
        rag_settings=rag_settings,
        metadata_bonus_fn=metadata_bonus_fn,
    )
    return service.retrieve(project_id=project_id, question=question)


__all__ = [
    "ContextItem",
    "GroupedResult",
    "RawHit",
    "RetrievalResult",
    "RetrievalService",
    "Source",
    "retrieve",
]
