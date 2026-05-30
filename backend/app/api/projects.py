from pathlib import Path
from contextlib import suppress
from collections.abc import Callable

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import load_settings
from app import models, repositories
from app.db import get_session
from app.models import Project
from app.schemas import ObjectSummary, ProjectDetail, ProjectSummary, ProjectUpdate
from app.services.ingestion import ingest_project
from app.services.storage import StorageService, get_default_storage_service
from app.services.vector_store import QdrantVectorStore


router = APIRouter(prefix="/projects", tags=["projects"])
LEGACY_QDRANT_COLLECTIONS = ("planning_rag_objects",)


def get_storage_service() -> StorageService:
    return get_default_storage_service()


def get_ingestion_task(
    storage_service: StorageService = Depends(get_storage_service),
) -> Callable[[str | int, list[str | int]], None]:
    def run_ingestion(project_id: str | int, file_ids: list[str | int]) -> None:
        ingest_project(project_id, file_ids, storage_service=storage_service)

    return run_ingestion


def get_vector_store() -> QdrantVectorStore:
    settings = load_settings()
    return QdrantVectorStore(
        url=settings.qdrant.url,
        collection_name=settings.qdrant.collection,
        cleanup_collection_names=LEGACY_QDRANT_COLLECTIONS,
    )


def _project_status(project: Project) -> str:
    statuses = {file.status for file in project.files}
    if not statuses:
        return "empty"
    if any(status == "failed" for status in statuses):
        return "failed"
    if all(status == "ready" for status in statuses):
        return "ready"
    if all(status == "indexed" for status in statuses):
        return "indexed"
    return "pending"


def _summary(project: Project) -> ProjectSummary:
    return ProjectSummary(
        id=project.id,
        name=project.name,
        status=_project_status(project),
        file_count=len(project.files),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _detail(project: Project) -> ProjectDetail:
    files = sorted(project.files, key=lambda file: file.id)
    return ProjectDetail(**_summary(project).model_dump(), files=files)


def _file_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    return suffix or "unknown"


@router.post(
    "/upload",
    response_model=ProjectDetail,
    status_code=status.HTTP_201_CREATED,
)
async def upload_project(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    session: Session = Depends(get_session),
    storage_service: StorageService = Depends(get_storage_service),
    ingestion_task: Callable[[str | int, list[str | int]], None] = Depends(
        get_ingestion_task
    ),
) -> ProjectDetail:
    if not files:
        raise HTTPException(status_code=400, detail="At least one file is required")

    first_filename = files[0].filename or "untitled"
    project_name = Path(first_filename).stem or first_filename
    project = models.Project(name=project_name)
    session.add(project)
    saved_paths: list[Path] = []

    uploaded_file_ids: list[int] = []
    try:
        session.flush()
        for upload in files:
            filename = upload.filename or "untitled"
            record = models.ProjectFile(
                project_id=project.id,
                filename=filename,
                path="",
                file_type=_file_type(filename),
                status="pending",
            )
            session.add(record)
            session.flush()
            uploaded_file_ids.append(record.id)
            saved_path = storage_service.save_upload(
                str(project.id), str(record.id), filename, await upload.read()
            )
            saved_paths.append(saved_path)
            record.path = str(saved_path)
        session.commit()
    except Exception as exc:
        session.rollback()
        for saved_path in saved_paths:
            with suppress(OSError, ValueError):
                storage_service.unlink_file(saved_path)
        if isinstance(exc, ValueError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise HTTPException(status_code=500, detail="Failed to save upload") from exc

    session.refresh(project)
    background_tasks.add_task(ingestion_task, project.id, uploaded_file_ids)
    return _detail(project)


@router.get("", response_model=list[ProjectSummary])
def list_projects(session: Session = Depends(get_session)) -> list[ProjectSummary]:
    projects = list(
        session.scalars(select(Project).order_by(Project.created_at.desc(), Project.id.desc()))
    )
    return [_summary(project) for project in projects]


@router.get("/{project_id}", response_model=ProjectDetail)
def get_project(
    project_id: int, session: Session = Depends(get_session)
) -> ProjectDetail:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return _detail(project)


@router.patch("/{project_id}", response_model=ProjectDetail)
def update_project(
    project_id: int,
    update: ProjectUpdate,
    session: Session = Depends(get_session),
) -> ProjectDetail:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    project.name = update.name
    session.commit()
    session.refresh(project)
    return _detail(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: int,
    session: Session = Depends(get_session),
    storage_service: StorageService = Depends(get_storage_service),
    vector_store: QdrantVectorStore = Depends(get_vector_store),
) -> None:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    with suppress(Exception):
        vector_store.delete_project(project_id)

    try:
        session.delete(project)
        session.flush()
        storage_service.delete_project_dir(str(project_id))
        session.commit()
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        session.rollback()
        raise HTTPException(
            status_code=500, detail="Failed to delete project files"
        ) from exc
    except Exception as exc:
        session.rollback()
        raise HTTPException(status_code=500, detail="Failed to delete project") from exc


@router.get("/{project_id}/objects", response_model=list[ObjectSummary])
def list_objects(
    project_id: int,
    object_type: str | None = None,
    file_id: int | None = None,
    page: int | None = None,
    heading: str | None = None,
    session: Session = Depends(get_session),
) -> list[ObjectSummary]:
    if session.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return repositories.list_project_objects(
        session,
        project_id,
        object_type=object_type,
        file_id=file_id,
        page=page,
        heading=heading,
    )
