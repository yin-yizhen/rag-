from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Project
from app.schemas import ChatRequest, ChatResponse, DebugRetrieveResponse
from app.services.chat import ChatService
from app.services.retrieval import RetrievalService


router = APIRouter(prefix="/projects", tags=["chat"])


def get_retrieval_service(session: Session = Depends(get_session)) -> RetrievalService:
    return RetrievalService(session=session)


def get_chat_service(
    session: Session = Depends(get_session),
    retrieval_service: RetrievalService = Depends(get_retrieval_service),
) -> ChatService:
    return ChatService(session=session, retrieval_service=retrieval_service)


@router.post("/{project_id}/chat", response_model=ChatResponse)
def chat(
    project_id: int,
    request: ChatRequest,
    session: Session = Depends(get_session),
    chat_service: ChatService = Depends(get_chat_service),
) -> ChatResponse:
    if session.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return chat_service.answer(
        project_id=str(project_id),
        question=request.question,
        session_id=request.session_id,
        include_retrieval_trace=request.include_retrieval_trace,
    )


@router.post("/{project_id}/debug/retrieve", response_model=DebugRetrieveResponse)
def debug_retrieve(
    project_id: int,
    request: ChatRequest,
    session: Session = Depends(get_session),
    chat_service: ChatService = Depends(get_chat_service),
) -> DebugRetrieveResponse:
    if session.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return chat_service.retrieve_debug(project_id=str(project_id), question=request.question)


__all__ = ["get_chat_service", "get_retrieval_service", "router"]
