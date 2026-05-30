from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app import db
from app.main import create_app


def test_default_database_path_is_repo_root_absolute_path():
    assert db.APP_DATA_DIR.is_absolute()
    assert db.APP_DATA_DIR.name == "data"
    assert db.APP_DATA_DIR.parent.name == "rag-project"
    assert db.APP_DATABASE_PATH == db.APP_DATA_DIR / "app.db"
    assert "backend/data/app.db" not in db.DATABASE_URL.replace("\\", "/")


def test_init_database_creates_all_tables_for_sqlite_engine(tmp_path: Path):
    db_path = tmp_path / "runtime.db"
    engine = create_engine(f"sqlite:///{db_path}")
    db.enable_sqlite_foreign_keys(engine)

    db.init_database(engine)

    table_names = set(inspect(engine).get_table_names())
    assert "projects" in table_names
    assert "project_files" in table_names
    assert "knowledge_objects" in table_names
    assert "chat_sessions" in table_names
    assert "chat_messages" in table_names


def test_create_app_initializes_configured_sqlite_schema(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "app.db"
    runtime_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    db.enable_sqlite_foreign_keys(runtime_engine)
    runtime_session = sessionmaker(
        bind=runtime_engine, autoflush=False, autocommit=False
    )

    monkeypatch.setattr(db, "engine", runtime_engine)
    monkeypatch.setattr(db, "SessionLocal", runtime_session)

    app = create_app()

    with TestClient(app):
        with runtime_engine.connect() as connection:
            project_count = connection.execute(
                text("SELECT COUNT(*) FROM projects")
            ).scalar_one()

    assert project_count == 0
