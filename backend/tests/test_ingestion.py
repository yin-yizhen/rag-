from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db import Base, enable_sqlite_foreign_keys
from app.models import KnowledgeObject, Project, ProjectFile
from app.services.ingestion import ingest_project
from app.services.parsing import ParsedDocument, ParsedElement
from app.services.storage import StorageService


def make_session_factory():
    engine = create_engine("sqlite:///:memory:")
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def make_file_session_factory(tmp_path: Path):
    db_path = tmp_path / "test.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"timeout": 0.1},
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    factory.test_db_path = db_path
    return factory


def create_pending_txt_file(session_factory, tmp_path: Path):
    storage = StorageService(tmp_path / "projects")
    with session_factory() as session:
        project = Project(name="Plan")
        session.add(project)
        session.flush()
        txt_path = storage.save_upload(
            str(project.id),
            "1",
            "plan.txt",
            b"Walkable streets\n\nTransit access",
        )
        file = ProjectFile(
            project_id=project.id,
            filename="plan.txt",
            path=str(txt_path),
            file_type="txt",
            status="pending",
        )
        session.add(file)
        session.commit()
        return project.id, file.id, storage


def create_pending_pdf_file(session_factory, tmp_path: Path):
    storage = StorageService(tmp_path / "projects")
    with session_factory() as session:
        project = Project(name="Plan")
        session.add(project)
        session.flush()
        pdf_path = storage.save_upload(
            str(project.id),
            "1",
            "plan.pdf",
            b"%PDF fake fixture",
        )
        file = ProjectFile(
            project_id=project.id,
            filename="plan.pdf",
            path=str(pdf_path),
            file_type="pdf",
            status="pending",
        )
        session.add(file)
        session.commit()
        return project.id, file.id, storage


def file_status(session_factory, file_id: int) -> str:
    with session_factory() as session:
        return session.get(ProjectFile, file_id).status


class RecordingEmbeddingClient:
    def __init__(self):
        self.texts = []

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.texts.append(list(texts))
        return [[float(index), 0.5] for index, _text in enumerate(texts, start=1)]


class VisibilityCheckingEmbeddingClient:
    def __init__(self, session_factory, file_id: int, persisted_sessions=None):
        independent_engine = create_engine(
            f"sqlite:///{session_factory.test_db_path.as_posix()}",
            connect_args={"timeout": 0.1},
        )
        enable_sqlite_foreign_keys(independent_engine)
        self.session_factory = sessionmaker(
            bind=independent_engine, autoflush=False, autocommit=False
        )
        self.file_id = file_id
        self.visible_statuses = []
        self.visible_object_counts = []
        self.concurrent_write_succeeded = False
        self.persisted_sessions = (
            persisted_sessions if persisted_sessions is not None else []
        )
        self.persist_session_in_transaction = []

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.persist_session_in_transaction.extend(
            bool(session.in_transaction()) for session in self.persisted_sessions
        )
        with self.session_factory() as session:
            file = session.get(ProjectFile, self.file_id)
            self.visible_statuses.append(file.status)
            self.visible_object_counts.append(
                session.query(KnowledgeObject)
                .filter(KnowledgeObject.file_id == self.file_id)
                .count()
            )
        with self.session_factory() as session:
            session.add(Project(name="Concurrent write during embedding"))
            session.commit()
            self.concurrent_write_succeeded = True
        return [[float(index), 0.5] for index, _text in enumerate(texts, start=1)]


class RecordingVectorStore:
    def __init__(self, session_factory, file_id: int, statuses: list[str]):
        self.objects = []
        self.object_ids = []
        self.embedding_texts = []
        self.vectors = []

    def upsert_objects(self, objects, vectors):
        self.objects.extend(objects)
        self.object_ids.extend(obj.id for obj in objects)
        self.embedding_texts.extend(obj.embedding_text for obj in objects)
        self.vectors.extend(vectors)


class FailingVectorStore:
    def upsert_objects(self, objects, vectors):
        raise RuntimeError("vector store unavailable")


class EnsureCollectionVectorStore:
    def __init__(self):
        self.calls = []

    def ensure_collection(self, dimension: int):
        self.calls.append(("ensure_collection", dimension))

    def upsert_objects(self, objects, vectors):
        self.calls.append(("upsert_objects", len(objects), len(vectors[0])))


def test_ingest_txt_file_indexes_objects_and_only_embeds_non_empty_rows(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)
    statuses = [file_status(session_factory, file_id)]

    def recording_parser(file_id_arg, filename, text):
        statuses.append(file_status(session_factory, file_id))
        return ParsedDocument(
            file_id=file_id_arg,
            filename=filename,
            page_count=1,
            elements=[ParsedElement(page=1, element_type="text", text=text)],
        )

    def recording_chunker(*args, **kwargs):
        statuses.append(file_status(session_factory, file_id))
        return [
            {
                "id": "temp-parent",
                "project_id": str(project_id),
                "file_id": str(file_id),
                "object_type": "parent_chunk",
                "display_text": "Walkable streets",
                "embedding_text": "",
                "page_start": 1,
                "page_end": 1,
                "heading_path": [],
                "metadata": {"source": "section"},
            },
            {
                "id": "temp-child",
                "project_id": str(project_id),
                "file_id": str(file_id),
                "object_type": "paragraph_chunk",
                "display_text": "Walkable streets",
                "embedding_text": "Walkable streets",
                "page_start": 1,
                "page_end": 1,
                "heading_path": [],
                "parent_id": "temp-parent",
                "metadata": {"page": 1},
            },
        ]

    embeddings = RecordingEmbeddingClient()
    vector_store = RecordingVectorStore(session_factory, file_id, statuses)

    def recording_insert_objects(session: Session, rows):
        statuses.append(session.get(ProjectFile, file_id).status)
        objects = [KnowledgeObject(**row) for row in rows]
        session.add_all(objects)
        session.flush()
        return objects

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        parse_txt_func=recording_parser,
        chunker=recording_chunker,
        insert_objects_func=recording_insert_objects,
        embedding_client=embeddings,
        vector_store=vector_store,
        storage_service=storage,
    )
    statuses.append(file_status(session_factory, file_id))

    assert statuses == ["pending", "parsing", "parsing", "indexing", "indexed"]
    with session_factory() as session:
        objects = session.query(KnowledgeObject).order_by(KnowledgeObject.id).all()
        assert len(objects) == 2
        assert objects[0].object_type == "parent_chunk"
        assert objects[1].parent_id == objects[0].id
        assert objects[0].object_metadata == {"source": "section"}

    assert embeddings.texts == [["Walkable streets"]]
    assert vector_store.embedding_texts == ["Walkable streets"]
    assert all(isinstance(object_id, int) for object_id in vector_store.object_ids)
    assert vector_store.object_ids[0] == objects[1].id


def test_ingest_commits_objects_before_embedding_starts(tmp_path):
    session_factory = make_file_session_factory(tmp_path)
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)
    persisted_sessions = []
    embeddings = VisibilityCheckingEmbeddingClient(
        session_factory, file_id, persisted_sessions
    )
    vector_store = RecordingVectorStore(session_factory, file_id, [])

    def one_chunk(*args, **kwargs):
        return [
            {
                "id": "chunk-1",
                "project_id": str(project_id),
                "file_id": str(file_id),
                "object_type": "paragraph_chunk",
                "display_text": "Committed before embedding",
                "embedding_text": "Committed before embedding",
                "page_start": 1,
                "page_end": 1,
                "heading_path": [],
                "metadata": {},
            }
        ]

    def recording_insert_objects(session: Session, rows):
        persisted_sessions.append(session)
        objects = [KnowledgeObject(**row) for row in rows]
        session.add_all(objects)
        session.flush()
        return objects

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        chunker=one_chunk,
        insert_objects_func=recording_insert_objects,
        embedding_client=embeddings,
        vector_store=vector_store,
        storage_service=storage,
    )

    assert embeddings.persist_session_in_transaction == [False]
    assert embeddings.visible_statuses == ["indexing"]
    assert embeddings.visible_object_counts == [1]
    assert embeddings.concurrent_write_succeeded is True
    assert file_status(session_factory, file_id) == "indexed"


def test_ingest_failed_parsing_sets_failed_status_and_error_message(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)

    def failing_parser(*args, **kwargs):
        raise ValueError("cannot parse txt")

    ingest_project(
        str(project_id),
        [str(file_id)],
        session_factory=session_factory,
        parse_txt_func=failing_parser,
        embedding_client=RecordingEmbeddingClient(),
        vector_store=RecordingVectorStore(session_factory, file_id, []),
        storage_service=storage,
    )

    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        assert file.status == "failed"
        assert file.error_message == "cannot parse txt"
        assert session.query(KnowledgeObject).count() == 0


def test_ingest_failed_with_empty_exception_message_stores_repr(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)

    class EmptyMessageError(Exception):
        def __str__(self):
            return ""

    def failing_parser(*args, **kwargs):
        raise EmptyMessageError()

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        parse_txt_func=failing_parser,
        embedding_client=RecordingEmbeddingClient(),
        vector_store=RecordingVectorStore(session_factory, file_id, []),
        storage_service=storage,
    )

    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        assert file.status == "failed"
        assert file.error_message == "EmptyMessageError()"


def test_ingest_accepts_injected_parser_for_txt_files(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)

    def parser(file_id_arg, filename, text):
        assert file_id_arg == str(file_id)
        assert filename == "plan.txt"
        assert text == "Walkable streets\n\nTransit access"
        return ParsedDocument(
            file_id=file_id_arg,
            filename=filename,
            page_count=1,
            elements=[
                ParsedElement(page=1, element_type="text", text="Injected parser text")
            ],
        )

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        parse_txt_func=parser,
        embedding_client=RecordingEmbeddingClient(),
        vector_store=RecordingVectorStore(session_factory, file_id, []),
        storage_service=storage,
    )

    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        assert file.page_count == 1
        assert file.status == "indexed"
        assert session.query(KnowledgeObject).count() > 0


def test_vector_upsert_failure_rolls_back_objects_and_marks_file_failed(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        embedding_client=RecordingEmbeddingClient(),
        vector_store=FailingVectorStore(),
        storage_service=storage,
    )

    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        assert file.status == "failed"
        assert file.error_message == "vector store unavailable"
        assert session.query(KnowledgeObject).count() == 0


def test_ingest_ensures_vector_collection_before_first_upsert(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)
    vector_store = EnsureCollectionVectorStore()

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        embedding_client=RecordingEmbeddingClient(),
        vector_store=vector_store,
        storage_service=storage,
    )

    assert vector_store.calls == [
        ("ensure_collection", 2),
        ("upsert_objects", 2, 2),
    ]


def test_ingest_batches_embedding_requests_before_upsert(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_txt_file(session_factory, tmp_path)
    embeddings = RecordingEmbeddingClient()
    vector_store = RecordingVectorStore(session_factory, file_id, [])

    def many_chunks(*args, **kwargs):
        return [
            {
                "id": f"chunk-{index}",
                "project_id": str(project_id),
                "file_id": str(file_id),
                "object_type": "paragraph_chunk",
                "display_text": f"Chunk {index}",
                "embedding_text": f"Chunk {index}",
                "page_start": 1,
                "page_end": 1,
                "heading_path": [],
                "metadata": {},
            }
            for index in range(17)
        ]

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        chunker=many_chunks,
        embedding_client=embeddings,
        vector_store=vector_store,
        storage_service=storage,
    )

    assert [len(batch) for batch in embeddings.texts] == [10, 7]
    assert len(vector_store.vectors) == 17
    assert file_status(session_factory, file_id) == "indexed"


def test_ingest_rejects_file_path_outside_storage_base_without_reading(tmp_path):
    session_factory = make_session_factory()
    outside_path = tmp_path / "outside.txt"
    outside_path.write_text("must not be read", encoding="utf-8")
    storage = StorageService(tmp_path / "projects")
    with session_factory() as session:
        project = Project(name="Plan")
        session.add(project)
        session.flush()
        file = ProjectFile(
            project_id=project.id,
            filename="outside.txt",
            path=str(outside_path),
            file_type="txt",
            status="pending",
        )
        session.add(file)
        session.commit()
        project_id = project.id
        file_id = file.id

    def parser(*args, **kwargs):
        raise AssertionError("parser should not read outside storage")

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        parse_txt_func=parser,
        embedding_client=RecordingEmbeddingClient(),
        vector_store=RecordingVectorStore(session_factory, file_id, []),
        storage_service=storage,
    )

    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        assert file.status == "failed"
        assert "outside storage base directory" in file.error_message
        assert session.query(KnowledgeObject).count() == 0


def test_ingest_pdf_dispatches_to_injected_pdf_parser(tmp_path):
    session_factory = make_session_factory()
    project_id, file_id, storage = create_pending_pdf_file(session_factory, tmp_path)
    calls = []

    def pdf_parser(project_id_arg, file_id_arg, filename, path, *, storage_service):
        calls.append(
            {
                "project_id": project_id_arg,
                "file_id": file_id_arg,
                "filename": filename,
                "path": path,
                "storage_service": storage_service,
            }
        )
        return ParsedDocument(
            file_id=file_id_arg,
            filename=filename,
            page_count=2,
            elements=[ParsedElement(page=1, element_type="text", text="PDF text")],
        )

    ingest_project(
        project_id,
        [file_id],
        session_factory=session_factory,
        parse_pdf_func=pdf_parser,
        embedding_client=RecordingEmbeddingClient(),
        vector_store=RecordingVectorStore(session_factory, file_id, []),
        storage_service=storage,
    )

    assert calls == [
        {
            "project_id": str(project_id),
            "file_id": str(file_id),
            "filename": "plan.pdf",
            "path": str(storage.originals_dir(str(project_id)) / "plan.pdf"),
            "storage_service": storage,
        }
    ]
    with session_factory() as session:
        file = session.get(ProjectFile, file_id)
        assert file.status == "indexed"
        assert file.page_count == 2
