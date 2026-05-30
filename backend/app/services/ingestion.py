from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.config import RagSettings, load_settings
from app.db import SessionLocal
from app.models import KnowledgeObject, ProjectFile
from app.services.chunking import chunk_pages
from app.services.embeddings import EmbeddingClient
from app.services.parsing import ParsedDocument, parse_pdf, parse_txt
from app.services.storage import StorageService
from app.services.vector_store import QdrantVectorStore


SessionFactory = Callable[[], Session]
EMBEDDING_BATCH_SIZE = 10


def ingest_project(
    project_id: str | int,
    file_ids: list[str | int],
    *,
    session_factory: SessionFactory | sessionmaker[Session] = SessionLocal,
    parse_txt_func: Callable[[str, str, str], ParsedDocument] = parse_txt,
    parse_pdf_func: Callable[..., ParsedDocument] = parse_pdf,
    chunker: Callable[..., list[dict[str, Any]]] = chunk_pages,
    insert_objects_func: Callable[
        [Session, list[dict[str, Any]]], list[KnowledgeObject]
    ]
    | None = None,
    embedding_client: Any | None = None,
    vector_store: Any | None = None,
    storage_service: StorageService | None = None,
    rag_settings: RagSettings | None = None,
) -> None:
    project_id_int = _to_int(project_id, "project_id")
    file_id_ints = [_to_int(file_id, "file_id") for file_id in file_ids]

    for file_id in file_id_ints:
        try:
            _set_file_status(session_factory, file_id, "parsing")
            dependencies = _resolve_dependencies(
                embedding_client=embedding_client,
                vector_store=vector_store,
                storage_service=storage_service,
                rag_settings=rag_settings,
            )
            parsed = _parse_file(
                session_factory,
                project_id_int,
                file_id,
                parse_txt_func=parse_txt_func,
                parse_pdf_func=parse_pdf_func,
                storage_service=dependencies["storage_service"],
            )
            chunks = chunker(
                str(project_id_int),
                str(file_id),
                parsed,
                parent_chunk_max_chars=dependencies[
                    "rag_settings"
                ].parent_chunk_max_chars,
                child_chunk_size=dependencies["rag_settings"].child_chunk_size,
                child_chunk_overlap=dependencies["rag_settings"].child_chunk_overlap,
                storage_service=dependencies["storage_service"],
            )
            _index_chunks_transaction(
                session_factory,
                project_id_int,
                file_id,
                parsed.page_count,
                chunks,
                insert_objects_func=insert_objects_func or _insert_objects_no_commit,
                embedding_client=dependencies["embedding_client"],
                vector_store=dependencies["vector_store"],
            )
        except Exception as exc:
            _set_file_status(
                session_factory,
                file_id,
                "failed",
                error_message=_exception_message(exc),
            )


def _resolve_dependencies(
    *,
    embedding_client: Any | None,
    vector_store: Any | None,
    storage_service: StorageService | None,
    rag_settings: RagSettings | None,
) -> dict[str, Any]:
    if embedding_client is not None and vector_store is not None:
        return {
            "embedding_client": embedding_client,
            "vector_store": vector_store,
            "storage_service": storage_service or StorageService(),
            "rag_settings": rag_settings or RagSettings(),
        }

    settings = load_settings()
    return {
        "embedding_client": embedding_client
        or EmbeddingClient(
            base_url=settings.llm.embedding_base_url,
            model=settings.llm.embedding_model,
            api_key=settings.llm.embedding_api_key,
            dimension=settings.llm.embedding_dimension,
        ),
        "vector_store": vector_store
        or QdrantVectorStore(
            url=settings.qdrant.url,
            collection_name=settings.qdrant.collection,
        ),
        "storage_service": storage_service or StorageService(),
        "rag_settings": rag_settings or settings.rag,
    }


def _parse_file(
    session_factory: SessionFactory | sessionmaker[Session],
    project_id: int,
    file_id: int,
    *,
    parse_txt_func: Callable[[str, str, str], ParsedDocument],
    parse_pdf_func: Callable[..., ParsedDocument],
    storage_service: StorageService,
) -> ParsedDocument:
    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        if file is None or file.project_id != project_id:
            raise ValueError(f"ProjectFile {file_id} was not found")
        filename = file.filename
        file_type = file.file_type.lower()
        path = _validated_stored_path(storage_service, file.path)

    if file_type == "txt":
        text = path.read_text(encoding="utf-8")
        return parse_txt_func(str(file_id), filename, text)
    if file_type == "pdf":
        return parse_pdf_func(
            str(project_id),
            str(file_id),
            filename,
            str(path),
            storage_service=storage_service,
        )
    raise ValueError(f"Unsupported file type: {file_type}")


def _index_chunks_transaction(
    session_factory: SessionFactory | sessionmaker[Session],
    project_id: int,
    file_id: int,
    page_count: int,
    chunks: list[dict[str, Any]],
    *,
    insert_objects_func: Callable[
        [Session, list[dict[str, Any]]], list[KnowledgeObject]
    ],
    embedding_client: Any,
    vector_store: Any,
) -> None:
    with session_factory() as session:
        try:
            file = session.get(ProjectFile, file_id)
            if file is None or file.project_id != project_id:
                raise ValueError(f"ProjectFile {file_id} was not found")
            file.status = "indexing"
            file.error_message = None
            file.page_count = page_count
            objects = _persist_chunks(
                session,
                project_id,
                file_id,
                chunks,
                insert_objects_func=insert_objects_func,
            )
            session.flush()
            session.expunge_all()
            session.commit()
        except Exception:
            session.rollback()
            raise

    try:
        _embed_and_upsert(
            objects,
            embedding_client=embedding_client,
            vector_store=vector_store,
        )
    except Exception as exc:
        _mark_indexing_failed_and_cleanup(
            session_factory,
            file_id,
            error_message=_exception_message(exc),
        )
        raise

    _set_file_status(session_factory, file_id, "indexed")


def _persist_chunks(
    session: Session,
    project_id: int,
    file_id: int,
    chunks: list[dict[str, Any]],
    *,
    insert_objects_func: Callable[
        [Session, list[dict[str, Any]]], list[KnowledgeObject]
    ],
) -> list[KnowledgeObject]:
    rows = [_object_row(project_id, file_id, chunk) for chunk in chunks]
    if not rows:
        return []

    temp_ids = [chunk.get("id") for chunk in chunks]
    parent_refs = [chunk.get("parent_id") for chunk in chunks]
    target_refs = [chunk.get("target_object_id") for chunk in chunks]

    objects = insert_objects_func(session, rows)
    session.flush()
    temp_to_db_id = {
        str(temp_id): obj.id
        for temp_id, obj in zip(temp_ids, objects)
        if temp_id is not None
    }
    for obj, parent_ref, target_ref in zip(objects, parent_refs, target_refs):
        if parent_ref is not None:
            obj.parent_id = _resolve_object_ref(parent_ref, temp_to_db_id)
        if target_ref is not None:
            obj.target_object_id = _resolve_object_ref(target_ref, temp_to_db_id)
    session.flush()
    return list(objects)


def _object_row(
    project_id: int,
    file_id: int,
    chunk: dict[str, Any],
) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "file_id": file_id,
        "object_type": chunk["object_type"],
        "display_text": chunk.get("display_text") or "",
        "embedding_text": chunk.get("embedding_text") or "",
        "page_start": chunk.get("page_start"),
        "page_end": chunk.get("page_end"),
        "heading_path": list(chunk.get("heading_path") or []),
        "object_metadata": chunk.get("object_metadata") or chunk.get("metadata") or {},
    }


def _insert_objects_no_commit(
    session: Session, rows: list[dict[str, Any]]
) -> list[KnowledgeObject]:
    objects = [KnowledgeObject(**row) for row in rows]
    session.add_all(objects)
    session.flush()
    return objects


def _embed_and_upsert(
    objects: list[KnowledgeObject],
    *,
    embedding_client: Any,
    vector_store: Any,
) -> None:
    embeddable = [obj for obj in objects if obj.embedding_text.strip()]
    if not embeddable:
        return

    vectors = _run_async(
        _embed_texts_in_batches(
            embedding_client,
            [obj.embedding_text for obj in embeddable],
            batch_size=EMBEDDING_BATCH_SIZE,
        )
    )
    if vectors and hasattr(vector_store, "ensure_collection"):
        vector_store.ensure_collection(len(vectors[0]))
    vector_store.upsert_objects(embeddable, vectors)


def _mark_indexing_failed_and_cleanup(
    session_factory: SessionFactory | sessionmaker[Session],
    file_id: int,
    *,
    error_message: str,
) -> None:
    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        if file is None:
            raise ValueError(f"ProjectFile {file_id} was not found")
        session.query(KnowledgeObject).filter(
            KnowledgeObject.file_id == file_id
        ).delete(synchronize_session=False)
        file.status = "failed"
        file.error_message = error_message
        session.commit()


async def _embed_texts_in_batches(
    embedding_client: Any, texts: list[str], *, batch_size: int
) -> list[list[float]]:
    vectors: list[list[float]] = []
    for index in range(0, len(texts), batch_size):
        vectors.extend(await embedding_client.embed_texts(texts[index : index + batch_size]))
    return vectors


def _set_file_status(
    session_factory: SessionFactory | sessionmaker[Session],
    file_id: int,
    status: str,
    *,
    page_count: int | None = None,
    error_message: str | None = None,
) -> None:
    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        if file is None:
            raise ValueError(f"ProjectFile {file_id} was not found")
        file.status = status
        file.error_message = error_message
        if page_count is not None:
            file.page_count = page_count
        session.commit()


def _exception_message(exc: Exception) -> str:
    return str(exc) or repr(exc)


def _validated_stored_path(storage_service: StorageService, path: str) -> Path:
    stored_path = Path(path)
    resolved_base = storage_service.base_dir.resolve()
    resolved_path = stored_path.resolve(strict=False)
    if resolved_path != resolved_base and resolved_base not in resolved_path.parents:
        raise ValueError(f"Stored file path is outside storage base directory: {path}")
    return resolved_path


def _resolve_object_ref(value: Any, temp_to_db_id: dict[str, int]) -> int:
    key = str(value)
    if key in temp_to_db_id:
        return temp_to_db_id[key]
    return _to_int(value, "object reference")


def _to_int(value: str | int | Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer id") from exc


def _run_async(awaitable: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(awaitable)
    raise RuntimeError("ingest_project cannot run inside an active event loop")


__all__ = ["ingest_project"]
