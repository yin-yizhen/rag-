from pathlib import Path
from typing import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


APP_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
APP_DATABASE_PATH = APP_DATA_DIR / "app.db"
APP_DATA_DIR.mkdir(exist_ok=True)

DATABASE_URL = f"sqlite:///{APP_DATABASE_PATH.as_posix()}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def enable_sqlite_foreign_keys(engine: Engine) -> None:
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


enable_sqlite_foreign_keys(engine)


def init_database(target_engine: Engine | None = None) -> None:
    if target_engine is None:
        target_engine = engine

    # Import models so SQLAlchemy registers all table metadata before create_all().
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=target_engine)


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
