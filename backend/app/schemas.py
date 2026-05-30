from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer


BEIJING_TZ = timezone(timedelta(hours=8))


def _beijing_isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(BEIJING_TZ).isoformat()


class FileSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    filename: str
    file_type: str
    page_count: int | None = None
    status: str
    error_message: str | None = None
    created_at: datetime

    @field_serializer("created_at")
    def serialize_created_at(self, value: datetime) -> str:
        return _beijing_isoformat(value)


class ObjectSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    file_id: int
    object_type: str
    display_text: str
    page_start: int | None = None
    page_end: int | None = None
    heading_path: list[str] = Field(default_factory=list)
    parent_id: int | None = None
    target_object_id: int | None = None
    metadata: dict[str, Any] = Field(
        default_factory=dict, validation_alias="object_metadata"
    )
    created_at: datetime

    @field_serializer("created_at")
    def serialize_created_at(self, value: datetime) -> str:
        return _beijing_isoformat(value)


class LinkedObjectSummary(BaseModel):
    id: int
    object_type: str
    display_text: str


class ObjectDetail(BaseModel):
    id: int
    object_type: str
    display_text: str
    embedding_text: str
    page_start: int | None = None
    page_end: int | None = None
    heading_path: list[str] = Field(default_factory=list)
    parent_id: int | None = None
    target_object_id: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    linked_parent: LinkedObjectSummary | None = None
    linked_target: LinkedObjectSummary | None = None


class ProjectSummary(BaseModel):
    id: int
    name: str
    status: str
    file_count: int
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def serialize_datetime(self, value: datetime) -> str:
        return _beijing_isoformat(value)


class ProjectDetail(ProjectSummary):
    files: list[FileSummary]


class ProjectUpdate(BaseModel):
    name: str


class SourceReference(BaseModel):
    object_id: int | None = None
    display_text: str
    file_name: str | None = None
    page: int | None = None
    heading_path: list[str] = Field(default_factory=list)
    object_type: str | None = None
    caption: str | None = None


class ChatResponse(BaseModel):
    session_id: int
    answer: str
    sources: list[SourceReference] = Field(default_factory=list)
    retrieval_trace: dict[str, Any] | None = None


class ChatRequest(BaseModel):
    question: str
    session_id: int | None = None
    include_retrieval_trace: bool = False


class RetrievalContextReference(BaseModel):
    object_id: int
    object_type: str
    display_text: str
    page_start: int | None = None
    page_end: int | None = None
    heading_path: list[str] = Field(default_factory=list)
    file_name: str | None = None
    caption: str | None = None
    score: float


class DebugRetrieveResponse(BaseModel):
    sources: list[SourceReference] = Field(default_factory=list)
    contexts: list[RetrievalContextReference] = Field(default_factory=list)
    retrieval_trace: dict[str, Any]
