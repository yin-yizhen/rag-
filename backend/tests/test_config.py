import app.config as config_module

from app.config import load_settings


CONFIG_TEXT = """
llm:
  chat_base_url: "http://chat.local/v1"
  chat_model: "chat-model"
  embedding_base_url: "http://embed.local/v1"
  embedding_model: "embed-model"
  embedding_dimension: 8
qdrant:
  url: "http://localhost:6333"
  collection: "planning_rag_objects"
rag:
  child_chunk_size: 800
  child_chunk_overlap: 120
  parent_chunk_max_chars: 3000
  retrieval_top_k: 50
  final_top_k: 6
  enable_rerank: true
pdf:
  remove_headers_footers: true
  detect_headings: true
  extract_tables: true
  extract_figures: true
"""


def test_load_settings_from_yaml_and_env(tmp_path, monkeypatch):
    config_file = tmp_path / "config.yaml"
    config_file.write_text(CONFIG_TEXT, encoding="utf-8")
    monkeypatch.setenv("CHAT_API_KEY", "chat-key")
    monkeypatch.setenv("EMBEDDING_API_KEY", "embed-key")

    settings = load_settings(config_file)

    assert settings.llm.chat_api_key == "chat-key"
    assert settings.llm.embedding_api_key == "embed-key"
    assert settings.llm.embedding_dimension == 8
    assert settings.rag.retrieval_top_k == 50
    assert settings.qdrant.collection == "planning_rag_objects"


def test_default_config_path_uses_repo_root_when_cwd_is_backend(tmp_path, monkeypatch):
    backend_dir = tmp_path / "backend"
    app_dir = backend_dir / "app"
    app_dir.mkdir(parents=True)
    (tmp_path / "config.yaml").write_text(CONFIG_TEXT, encoding="utf-8")
    monkeypatch.setattr(config_module, "__file__", str(app_dir / "config.py"))
    monkeypatch.chdir(backend_dir)

    settings = load_settings()

    assert settings.llm.chat_model == "chat-model"
    assert settings.qdrant.collection == "planning_rag_objects"


def test_default_env_file_loads_from_repo_root_without_overriding_process_env(
    tmp_path, monkeypatch
):
    backend_dir = tmp_path / "backend"
    app_dir = backend_dir / "app"
    app_dir.mkdir(parents=True)
    (tmp_path / "config.yaml").write_text(CONFIG_TEXT, encoding="utf-8")
    (tmp_path / ".env").write_text(
        """
# local secrets
CHAT_API_KEY="dotenv-chat-key"
EMBEDDING_API_KEY='dotenv-embed-key'
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "__file__", str(app_dir / "config.py"))
    monkeypatch.chdir(backend_dir)
    monkeypatch.setenv("CHAT_API_KEY", "process-chat-key")
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)

    settings = load_settings()

    assert settings.llm.chat_api_key == "process-chat-key"
    assert settings.llm.embedding_api_key == "dotenv-embed-key"
