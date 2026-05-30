from __future__ import annotations

from dataclasses import asdict
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import load_settings
from app.models import ChatMessage, ChatSession
from app.schemas import ChatResponse, SourceReference
from app.services.retrieval import RetrievalResult, RetrievalService, Source


SYSTEM_PROMPT = """你是城乡规划项目资料问答助手。
只能基于提供的项目资料回答。
如果资料中没有依据，明确说“未在当前项目资料中找到依据”。
不要在答案末尾列来源清单，来源由系统单独展示。
每个有依据的关键句或段落末尾使用上下文编号作为角标，例如 [1]、[2]。
编号必须来自提供的上下文编号，不要编造编号。
如果上下文包含章节标题，答案必须先展示原文的章节标题。
如果上下文包含“第一、第二、一是、二是、（1）、（2）”等原文分点，优先沿用原文分点和措辞。
除非用户明确要求归纳分类，否则不要跨来源重新归类或改写成新的分类体系。
同一章节的多个上下文必须按原文顺序组织答案，不要按相似度顺序重排。"""

NO_EVIDENCE_ANSWER = "未在当前项目资料中找到依据"


class OpenAICompatibleChatClient:
    def __init__(self, *, base_url: str, api_key: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def create_chat_completion(self, payload: dict[str, Any]) -> str:
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        with httpx.Client(trust_env=False) as client:
            response = client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=60,
            )
        response.raise_for_status()
        data = response.json()
        return str(data["choices"][0]["message"]["content"])


class ChatService:
    def __init__(
        self,
        *,
        session: Session,
        retrieval_service: RetrievalService,
        chat_client: Any | None = None,
        chat_model: str | None = None,
    ) -> None:
        self.session = session
        self.retrieval_service = retrieval_service
        self.chat_client = chat_client
        self.chat_model = chat_model

    def answer(
        self,
        *,
        project_id: str,
        question: str,
        session_id: int | None = None,
        include_retrieval_trace: bool = False,
    ) -> dict[str, Any]:
        retrieval = self.retrieval_service.retrieve(project_id=project_id, question=question)
        session_record = self._get_or_create_session(
            project_id=int(project_id), session_id=session_id
        )
        self.session.add(
            ChatMessage(
                session_id=session_record.id,
                role="user",
                content=question,
                sources=[],
            )
        )

        if not retrieval.final_contexts:
            answer = NO_EVIDENCE_ANSWER
        else:
            answer = self._call_chat_model(question=question, retrieval=retrieval)

        source_dicts = [self.source_to_response_dict(source) for source in retrieval.sources]
        self.session.add(
            ChatMessage(
                session_id=session_record.id,
                role="assistant",
                content=answer,
                sources=source_dicts,
            )
        )
        self.session.commit()
        return ChatResponse(
            session_id=session_record.id,
            answer=answer,
            sources=[SourceReference.model_validate(source) for source in source_dicts],
            retrieval_trace=(
                self.retrieval_trace(retrieval) if include_retrieval_trace else None
            ),
        ).model_dump()

    def retrieve_debug(self, *, project_id: str, question: str) -> dict[str, Any]:
        retrieval = self.retrieval_service.retrieve(project_id=project_id, question=question)
        return {
            "sources": [self.source_to_response_dict(source) for source in retrieval.sources],
            "contexts": [asdict(context) for context in retrieval.final_contexts],
            "retrieval_trace": self.retrieval_trace(retrieval),
        }

    def _get_or_create_session(
        self, *, project_id: int, session_id: int | None
    ) -> ChatSession:
        if session_id is not None:
            existing = self.session.scalar(
                select(ChatSession).where(ChatSession.id == session_id)
            )
            if existing is not None and existing.project_id == project_id:
                return existing
        session_record = ChatSession(project_id=project_id)
        self.session.add(session_record)
        self.session.flush()
        return session_record

    def _call_chat_model(self, *, question: str, retrieval: RetrievalResult) -> str:
        dependencies = self._chat_dependencies()
        payload = {
            "model": dependencies["chat_model"],
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"上下文：\n{self._format_context(retrieval)}\n\n问题：{question}",
                },
            ],
        }
        return str(dependencies["chat_client"].create_chat_completion(payload))

    def _chat_dependencies(self) -> dict[str, Any]:
        if self.chat_client is not None and self.chat_model is not None:
            return {"chat_client": self.chat_client, "chat_model": self.chat_model}
        settings = load_settings()
        return {
            "chat_client": self.chat_client
            or OpenAICompatibleChatClient(
                base_url=settings.llm.chat_base_url,
                api_key=settings.llm.chat_api_key,
            ),
            "chat_model": self.chat_model or settings.llm.chat_model,
        }

    def _format_context(self, retrieval: RetrievalResult) -> str:
        blocks = []
        for index, context in enumerate(retrieval.final_contexts, start=1):
            heading = " > ".join(context.heading_path)
            parts = [
                f"[{index}] 原文顺序 {index}",
                f"文件：{context.file_name or ''}",
                f"章节：{heading}",
                f"页码：{context.page_start or ''}",
                f"对象类型：{context.object_type}",
            ]
            if context.caption:
                parts.append(f"标题：{context.caption}")
            blocks.append("；".join(parts) + f"\n{context.display_text}")
        return "\n\n".join(blocks)

    def retrieval_trace(self, retrieval: RetrievalResult) -> dict[str, Any]:
        return {
            "raw_hits": [asdict(hit) for hit in retrieval.raw_hits],
            "grouped_results": [asdict(group) for group in retrieval.grouped_results],
        }

    def source_to_response_dict(self, source: Source) -> dict[str, Any]:
        return SourceReference(
            object_id=source.object_id,
            display_text=source.display_text or "",
            file_name=source.file_name,
            page=source.page,
            heading_path=list(source.heading_path or []),
            object_type=source.object_type,
            caption=source.caption,
        ).model_dump()


def source_to_dict(source: Source) -> dict[str, Any]:
    return SourceReference(
        object_id=source.object_id,
        display_text=source.display_text or "",
        file_name=source.file_name,
        page=source.page,
        heading_path=list(source.heading_path or []),
        object_type=source.object_type,
        caption=source.caption,
    ).model_dump()


__all__ = [
    "ChatService",
    "NO_EVIDENCE_ANSWER",
    "OpenAICompatibleChatClient",
    "SYSTEM_PROMPT",
]
