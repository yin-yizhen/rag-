from __future__ import annotations

from typing import Any

from sqlalchemy import String, cast, or_, select
from sqlalchemy.orm import Session

from app.models import KnowledgeObject, Project, ProjectFile


def create_project(session: Session, name: str) -> Project:
    project = Project(name=name)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


def create_file(
    session: Session,
    *,
    project_id: int,
    filename: str,
    path: str,
    file_type: str,
    page_count: int | None = None,
    status: str = "uploaded",
    error_message: str | None = None,
) -> ProjectFile:
    file = ProjectFile(
        project_id=project_id,
        filename=filename,
        path=path,
        file_type=file_type,
        page_count=page_count,
        status=status,
        error_message=error_message,
    )
    session.add(file)
    session.commit()
    session.refresh(file)
    return file


def update_file_status(
    session: Session,
    file_id: int,
    status: str,
    error_message: str | None = None,
) -> ProjectFile:
    file = session.get(ProjectFile, file_id)
    if file is None:
        raise ValueError(f"ProjectFile {file_id} was not found")

    file.status = status
    file.error_message = error_message
    session.commit()
    session.refresh(file)
    return file


def insert_objects_bulk(
    session: Session, object_rows: list[dict[str, Any]]
) -> list[KnowledgeObject]:
    objects = [KnowledgeObject(**row) for row in object_rows]
    session.add_all(objects)
    session.commit()
    for obj in objects:
        session.refresh(obj)
    return objects


def list_project_files(session: Session, project_id: int) -> list[ProjectFile]:
    statement = (
        select(ProjectFile)
        .where(ProjectFile.project_id == project_id)
        .order_by(ProjectFile.created_at, ProjectFile.id)
    )
    return list(session.scalars(statement))


def list_project_objects(
    session: Session,
    project_id: int,
    *,
    file_id: int | None = None,
    object_type: str | None = None,
    parent_id: int | None = None,
    root_only: bool = False,
    page: int | None = None,
    heading: str | None = None,
) -> list[KnowledgeObject]:
    statement = select(KnowledgeObject).where(KnowledgeObject.project_id == project_id)
    if file_id is not None:
        statement = statement.where(KnowledgeObject.file_id == file_id)
    if object_type is not None:
        statement = statement.where(KnowledgeObject.object_type == object_type)
    if parent_id is not None:
        statement = statement.where(KnowledgeObject.parent_id == parent_id)
    if root_only:
        statement = statement.where(KnowledgeObject.parent_id.is_(None))
    if page is not None:
        statement = statement.where(
            KnowledgeObject.page_start <= page,
            KnowledgeObject.page_end >= page,
        )

    statement = statement.order_by(
        KnowledgeObject.page_start, KnowledgeObject.created_at, KnowledgeObject.id
    )
    objects = list(session.scalars(statement))
    if heading is not None:
        heading_term = heading.casefold()
        objects = [
            obj
            for obj in objects
            if any(heading_term in item.casefold() for item in obj.heading_path)
        ]
    return objects


def fetch_object_detail(session: Session, object_id: int) -> KnowledgeObject | None:
    return session.get(KnowledgeObject, object_id)


def fetch_project_object(
    session: Session, project_id: int, object_id: int
) -> KnowledgeObject | None:
    statement = select(KnowledgeObject).where(
        KnowledgeObject.project_id == project_id,
        KnowledgeObject.id == object_id,
    )
    return session.scalar(statement)


def search_project_objects_by_terms(
    session: Session,
    project_id: int,
    terms: list[str],
    *,
    object_types: set[str] | None = None,
    limit: int = 30,
) -> list[KnowledgeObject]:
    cleaned_terms = [term for term in terms if term]
    if not cleaned_terms:
        return []

    statement = select(KnowledgeObject).where(KnowledgeObject.project_id == project_id)
    if object_types is not None:
        statement = statement.where(KnowledgeObject.object_type.in_(object_types))

    clauses = []
    heading_text = cast(KnowledgeObject.heading_path, String)
    for term in cleaned_terms:
        pattern = f"%{term}%"
        clauses.extend(
            [
                KnowledgeObject.display_text.ilike(pattern),
                KnowledgeObject.embedding_text.ilike(pattern),
                heading_text.ilike(pattern),
            ]
        )
    statement = statement.where(or_(*clauses)).order_by(
        KnowledgeObject.page_start, KnowledgeObject.id
    )
    return list(session.scalars(statement.limit(limit)))


def list_neighbor_evidence_objects(
    session: Session,
    project_id: int,
    anchor: KnowledgeObject,
    *,
    limit: int = 2,
) -> list[KnowledgeObject]:
    if anchor.file_id is None:
        return []

    if anchor.object_type == "table_object":
        wanted_types = {"paragraph_chunk", "child_chunk"}
    elif anchor.object_type in {"paragraph_chunk", "child_chunk", "parent_chunk"}:
        wanted_types = {"table_object"}
    else:
        return []

    statement = (
        select(KnowledgeObject)
        .where(KnowledgeObject.project_id == project_id)
        .where(KnowledgeObject.file_id == anchor.file_id)
        .where(KnowledgeObject.object_type.in_(wanted_types))
        .order_by(KnowledgeObject.page_start, KnowledgeObject.id)
    )
    candidates = list(session.scalars(statement))
    anchor_heading = list(anchor.heading_path or [])
    anchor_start = anchor.page_start or 0
    anchor_end = anchor.page_end or anchor_start
    neighbors = [
        obj
        for obj in candidates
        if obj.id != anchor.id
        and list(obj.heading_path or []) == anchor_heading
        and _page_distance(anchor_start, anchor_end, obj.page_start, obj.page_end) <= 1
    ]
    neighbors.sort(
        key=lambda obj: (
            _page_distance(anchor_start, anchor_end, obj.page_start, obj.page_end),
            obj.page_start or 999999,
            obj.id,
        )
    )
    return neighbors[:limit]


def _page_distance(
    anchor_start: int,
    anchor_end: int,
    page_start: int | None,
    page_end: int | None,
) -> int:
    candidate_start = page_start or anchor_start
    candidate_end = page_end or candidate_start
    if candidate_end < anchor_start:
        return anchor_start - candidate_end
    if candidate_start > anchor_end:
        return candidate_start - anchor_end
    return 0
