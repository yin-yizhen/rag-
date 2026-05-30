from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class LlmSettings(BaseModel):
    chat_base_url: str
    chat_model: str
    embedding_base_url: str
    embedding_model: str
    embedding_dimension: int
    chat_api_key: str = ""
    embedding_api_key: str = ""


class QdrantSettings(BaseModel):
    url: str
    collection: str


class RagSettings(BaseModel):
    child_chunk_size: int = 800
    child_chunk_overlap: int = 120
    parent_chunk_max_chars: int = 3000
    retrieval_top_k: int = 50
    final_top_k: int = 6
    enable_rerank: bool = True


class PdfSettings(BaseModel):
    remove_headers_footers: bool = True
    detect_headings: bool = True
    extract_tables: bool = True
    extract_figures: bool = True


class AppSettings(BaseModel):
    llm: LlmSettings
    qdrant: QdrantSettings
    rag: RagSettings = Field(default_factory=RagSettings)
    pdf: PdfSettings = Field(default_factory=PdfSettings)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _read_dotenv(dotenv_path: Path) -> dict[str, str]:
    if not dotenv_path.exists():
        return {}

    values: dict[str, str] = {}
    for line in dotenv_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue

        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key] = value
    return values


def load_settings(config_path: str | Path | None = None) -> AppSettings:
    if config_path is None:
        root = _repo_root()
        path = root / "config.yaml"
        dotenv_path = root / ".env"
    else:
        path = Path(config_path)
        dotenv_path = path.parent / ".env"

    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    dotenv_values = _read_dotenv(dotenv_path)

    raw.setdefault("llm", {})
    raw["llm"]["chat_api_key"] = os.getenv(
        "CHAT_API_KEY", dotenv_values.get("CHAT_API_KEY", "")
    )
    raw["llm"]["embedding_api_key"] = os.getenv(
        "EMBEDDING_API_KEY", dotenv_values.get("EMBEDDING_API_KEY", "")
    )
    return AppSettings.model_validate(raw)
