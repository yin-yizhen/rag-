from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import chat, objects, projects
from app.db import init_database


def create_app() -> FastAPI:
    init_database()
    app = FastAPI(title="Planning RAG", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(projects.router, prefix="/api")
    app.include_router(objects.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")

    return app


app = create_app()
