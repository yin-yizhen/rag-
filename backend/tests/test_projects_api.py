from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, enable_sqlite_foreign_keys, get_session
from app.main import create_app
from app.models import Project, ProjectFile
from app.api.projects import get_ingestion_task, get_storage_service, get_vector_store
from app.services.storage import StorageService


class FailingStorageService(StorageService):
    def __init__(self, base_dir: Path):
        super().__init__(base_dir)

    def save_upload(
        self, project_id: str, file_id: str, filename: str, content: bytes
    ) -> Path:
        raise OSError("disk full")


class FailingSecondSaveStorageService(StorageService):
    def __init__(self, base_dir: Path):
        super().__init__(base_dir)
        self.save_count = 0

    def save_upload(
        self, project_id: str, file_id: str, filename: str, content: bytes
    ) -> Path:
        self.save_count += 1
        if self.save_count == 2:
            raise OSError("disk full")
        return super().save_upload(project_id, file_id, filename, content)


class RecordingVectorStore:
    def __init__(self):
        self.deleted_project_ids = []

    def delete_project(self, project_id):
        self.deleted_project_ids.append(str(project_id))


class FailingDeleteVectorStore:
    def __init__(self):
        self.deleted_project_ids = []

    def delete_project(self, project_id):
        self.deleted_project_ids.append(str(project_id))
        raise RuntimeError("qdrant unavailable")


class FailingDeleteStorageService(StorageService):
    def __init__(self, base_dir: Path):
        super().__init__(base_dir)

    def delete_project_dir(self, project_id: str) -> None:
        raise OSError("locked")


def make_client(tmp_path: Path) -> TestClient:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_session():
        session: Session = testing_session()
        try:
            yield session
        finally:
            session.close()

    app = create_app()
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[get_storage_service] = lambda: StorageService(
        tmp_path / "projects"
    )
    app.dependency_overrides[get_ingestion_task] = (
        lambda: lambda _project_id, _file_ids: None
    )
    return TestClient(app)


def make_client_with_session(tmp_path: Path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_session():
        session: Session = testing_session()
        try:
            yield session
        finally:
            session.close()

    vector_store = RecordingVectorStore()
    app = create_app()
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[get_storage_service] = lambda: StorageService(
        tmp_path / "projects"
    )
    app.dependency_overrides[get_ingestion_task] = (
        lambda: lambda _project_id, _file_ids: None
    )
    app.dependency_overrides[get_vector_store] = lambda: vector_store
    return TestClient(app), testing_session, vector_store


def upload_files(client: TestClient, filenames: list[str]):
    files = [
        ("files", (filename, f"content for {filename}".encode(), "text/plain"))
        for filename in filenames
    ]
    return client.post("/api/projects/upload", files=files)


def test_upload_one_txt_creates_one_project_and_one_file(tmp_path):
    client = make_client(tmp_path)

    response = upload_files(client, ["neighborhood-plan.txt"])

    assert response.status_code == 201
    payload = response.json()
    assert payload["name"] == "neighborhood-plan"
    assert len(payload["files"]) == 1
    assert payload["files"][0]["filename"] == "neighborhood-plan.txt"
    assert payload["files"][0]["status"] == "pending"
    stored_path = tmp_path / "projects" / str(payload["id"]) / "originals"
    assert (stored_path / "neighborhood-plan.txt").read_bytes() == (
        b"content for neighborhood-plan.txt"
    )


def test_upload_normalizes_unsafe_windows_filename_in_storage_path(tmp_path):
    client = make_client(tmp_path)

    response = upload_files(client, ['bad<>:"|?*.txt'])

    assert response.status_code == 201
    payload = response.json()
    stored_path = tmp_path / "projects" / str(payload["id"]) / "originals"
    stored_files = list(stored_path.iterdir())
    assert len(stored_files) == 1
    assert not set('<>:"/\\|?*') & set(stored_files[0].name)
    assert stored_files[0].read_bytes() == b'content for bad<>:"|?*.txt'


def test_upload_two_files_creates_one_project_and_two_files(tmp_path):
    client = make_client(tmp_path)

    response = upload_files(client, ["strategy.txt", "appendix.txt"])

    assert response.status_code == 201
    payload = response.json()
    assert payload["name"] == "strategy"
    assert [file["filename"] for file in payload["files"]] == [
        "strategy.txt",
        "appendix.txt",
    ]
    assert [file["status"] for file in payload["files"]] == ["pending", "pending"]


def test_get_projects_returns_created_project(tmp_path):
    client = make_client(tmp_path)
    created = upload_files(client, ["district.txt"]).json()

    response = client.get("/api/projects")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["id"] == created["id"]
    assert payload[0]["name"] == "district"
    assert payload[0]["file_count"] == 1


def test_get_project_returns_files_and_status(tmp_path):
    client = make_client(tmp_path)
    created = upload_files(client, ["survey.txt", "policy.txt"]).json()

    response = client.get(f"/api/projects/{created['id']}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == created["id"]
    assert payload["status"] == "pending"
    assert [file["filename"] for file in payload["files"]] == [
        "survey.txt",
        "policy.txt",
    ]
    assert all(file["status"] == "pending" for file in payload["files"])


def test_patch_project_renames_project(tmp_path):
    client = make_client(tmp_path)
    created = upload_files(client, ["old-name.txt"]).json()

    response = client.patch(
        f"/api/projects/{created['id']}", json={"name": "Renamed project"}
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Renamed project"
    detail = client.get(f"/api/projects/{created['id']}").json()
    assert detail["name"] == "Renamed project"


def test_upload_rolls_back_database_rows_when_storage_write_fails(tmp_path):
    client, testing_session, _vector_store = make_client_with_session(tmp_path)
    client.app.dependency_overrides[get_storage_service] = lambda: FailingStorageService(
        tmp_path / "projects"
    )

    response = upload_files(client, ["will-fail.txt"])

    assert response.status_code == 500
    with testing_session() as session:
        assert session.query(Project).count() == 0
        assert session.query(ProjectFile).count() == 0


def test_upload_cleans_saved_files_when_later_file_write_fails(tmp_path):
    client, testing_session, _vector_store = make_client_with_session(tmp_path)
    client.app.dependency_overrides[
        get_storage_service
    ] = lambda: FailingSecondSaveStorageService(tmp_path / "projects")

    response = upload_files(client, ["saved-first.txt", "fails-second.txt"])

    assert response.status_code == 500
    with testing_session() as session:
        assert session.query(Project).count() == 0
        assert session.query(ProjectFile).count() == 0
    originals = tmp_path / "projects" / "1" / "originals"
    assert originals.exists()
    assert list(originals.iterdir()) == []


def test_delete_project_removes_database_rows_vectors_and_local_files(tmp_path):
    client, testing_session, vector_store = make_client_with_session(tmp_path)
    created = upload_files(client, ["delete-me.txt"]).json()
    project_dir = tmp_path / "projects" / str(created["id"])
    assert project_dir.exists()

    response = client.delete(f"/api/projects/{created['id']}")

    assert response.status_code == 204
    assert vector_store.deleted_project_ids == [str(created["id"])]
    assert not project_dir.exists()
    with testing_session() as session:
        assert session.query(Project).count() == 0
        assert session.query(ProjectFile).count() == 0


def test_delete_project_removes_database_and_files_when_vector_cleanup_fails(tmp_path):
    client, testing_session, _vector_store = make_client_with_session(tmp_path)
    failing_vector_store = FailingDeleteVectorStore()
    client.app.dependency_overrides[get_vector_store] = lambda: failing_vector_store
    created = upload_files(client, ["delete-even-if-qdrant-down.txt"]).json()
    project_dir = tmp_path / "projects" / str(created["id"])

    response = client.delete(f"/api/projects/{created['id']}")

    assert response.status_code == 204
    assert failing_vector_store.deleted_project_ids == [str(created["id"])]
    assert not project_dir.exists()
    with testing_session() as session:
        assert session.query(Project).count() == 0
        assert session.query(ProjectFile).count() == 0


def test_delete_project_keeps_database_row_when_local_file_cleanup_fails(tmp_path):
    client, testing_session, vector_store = make_client_with_session(tmp_path)
    created = upload_files(client, ["keep-db-if-files-fail.txt"]).json()
    client.app.dependency_overrides[
        get_storage_service
    ] = lambda: FailingDeleteStorageService(tmp_path / "projects")

    response = client.delete(f"/api/projects/{created['id']}")

    assert response.status_code == 500
    assert response.json()["detail"] == "Failed to delete project files"
    assert vector_store.deleted_project_ids == [str(created["id"])]
    with testing_session() as session:
        assert session.query(Project).count() == 1
        assert session.query(ProjectFile).count() == 1


def test_delete_project_returns_404_for_missing_project(tmp_path):
    client, _testing_session, vector_store = make_client_with_session(tmp_path)

    response = client.delete("/api/projects/999")

    assert response.status_code == 404
    assert vector_store.deleted_project_ids == []


def test_project_times_are_serialized_as_beijing_time(tmp_path):
    client = make_client(tmp_path)
    created = upload_files(client, ["time.txt"]).json()

    assert created["created_at"].endswith("+08:00")
    assert created["updated_at"].endswith("+08:00")
    assert created["files"][0]["created_at"].endswith("+08:00")
