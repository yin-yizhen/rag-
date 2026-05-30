from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.chat import get_chat_service
from app.db import Base, enable_sqlite_foreign_keys, get_session
from app.main import create_app
from app.models import ChatMessage, ChatSession, KnowledgeObject, Project, ProjectFile
from app.services.chat import ChatService, NO_EVIDENCE_ANSWER, OpenAICompatibleChatClient
from app.services.retrieval import ContextItem, GroupedResult, RetrievalResult, Source


class FakeRetrievalService:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def retrieve(self, project_id, question):
        self.calls.append({"project_id": project_id, "question": question})
        return self.results.pop(0)


class FakeChatClient:
    def __init__(self, answers=None):
        self.answers = list(answers or ["Answer from model"])
        self.calls = []

    def create_chat_completion(self, payload):
        self.calls.append(payload)
        return self.answers.pop(0)


def test_openai_compatible_chat_client_disables_environment_proxy(monkeypatch):
    client_options = []

    class RecordingResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "Answer"}}]}

    class RecordingClient:
        def __init__(self, **kwargs):
            client_options.append(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return None

        def post(self, url, **kwargs):
            return RecordingResponse()

    monkeypatch.setattr("app.services.chat.httpx.Client", RecordingClient)
    client = OpenAICompatibleChatClient(base_url="http://127.0.0.1:8100/v1")

    assert client.create_chat_completion({"messages": []}) == "Answer"
    assert client_options == [{"trust_env": False}]


def make_client_with_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    def override_get_session():
        session: Session = testing_session()
        try:
            yield session
        finally:
            session.close()

    app = create_app()
    app.dependency_overrides[get_session] = override_get_session
    return TestClient(app), testing_session


def seed_project(session, name="Community plan"):
    project = Project(name=name)
    session.add(project)
    session.flush()
    file = ProjectFile(
        project_id=project.id,
        filename="community-plan.pdf",
        path="community-plan.pdf",
        file_type="pdf",
        status="ready",
    )
    session.add(file)
    session.flush()
    table = KnowledgeObject(
        project_id=project.id,
        file_id=file.id,
        object_type="table_object",
        display_text="Table 2 Community service facility requirements",
        embedding_text="community service facility requirements",
        page_start=8,
        page_end=8,
        heading_path=["Chapter 2", "2.1 Service standards"],
        object_metadata={"caption": "Table 2 Community service facility requirements"},
    )
    session.add(table)
    session.commit()
    return project, file, table


def retrieval_with_context(file, table, *, grouped_results=None):
    return RetrievalResult(
        raw_hits=[],
        grouped_results=grouped_results or [],
        final_contexts=[
            ContextItem(
                object_id=table.id,
                object_type="table_object",
                display_text=table.display_text,
                page_start=8,
                page_end=8,
                heading_path=["Chapter 2", "2.1 Service standards"],
                file_name=file.filename,
                caption="Table 2 Community service facility requirements",
                score=0.91,
            )
        ],
        sources=[
            Source(
                object_id=table.id,
                file_id=file.id,
                file_name=file.filename,
                page=8,
                page_start=8,
                page_end=8,
                heading_path=["Chapter 2", "2.1 Service standards"],
                object_type="table_object",
                caption="Table 2 Community service facility requirements",
                display_text=table.display_text,
            )
        ],
    )


def retrieval_without_context():
    return RetrievalResult(raw_hits=[], grouped_results=[], final_contexts=[], sources=[])


def override_chat_service_factory(retrieval, chat_client):
    def override_chat_service(session: Session = Depends(get_session)):
        return ChatService(
            session=session,
            retrieval_service=retrieval,
            chat_client=chat_client,
            chat_model="fake-chat",
        )

    return override_chat_service


def test_chat_endpoint_stores_messages_and_returns_schema_shaped_response():
    client, testing_session = make_client_with_session()
    with testing_session() as session:
        project, file, table = seed_project(session)
        project_id = project.id

    retrieval = FakeRetrievalService([retrieval_with_context(file, table)])
    chat_client = FakeChatClient(["Configured within the 15-minute living circle."])
    client.app.dependency_overrides[get_chat_service] = override_chat_service_factory(
        retrieval, chat_client
    )

    response = client.post(
        f"/api/projects/{project_id}/chat",
        json={"question": "How should the 15-minute living circle be configured?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "session_id": payload["session_id"],
        "answer": "Configured within the 15-minute living circle.",
        "sources": [
            {
                "object_id": table.id,
                "display_text": "Table 2 Community service facility requirements",
                "file_name": "community-plan.pdf",
                "page": 8,
                "heading_path": ["Chapter 2", "2.1 Service standards"],
                "object_type": "table_object",
                "caption": "Table 2 Community service facility requirements",
            }
        ],
        "retrieval_trace": None,
    }
    assert isinstance(payload["session_id"], int)
    assert retrieval.calls == [
        {
            "project_id": str(project_id),
            "question": "How should the 15-minute living circle be configured?",
        }
    ]
    assert chat_client.calls[0]["model"] == "fake-chat"
    system_prompt = chat_client.calls[0]["messages"][0]["content"]
    user_prompt = chat_client.calls[0]["messages"][1]["content"]
    assert "不要在答案末尾列来源清单" in system_prompt
    assert "例如 [1]、[2]" in system_prompt
    assert "答案必须先展示原文的章节标题" in system_prompt
    assert "不要按相似度顺序重排" in system_prompt
    assert "[1] 原文顺序 1；文件：community-plan.pdf" in user_prompt
    assert "原文顺序 1" in user_prompt
    assert "对象类型：table_object" in user_prompt

    with testing_session() as session:
        messages = list(session.scalars(select(ChatMessage).order_by(ChatMessage.id)))
    assert [(message.role, message.content) for message in messages] == [
        ("user", "How should the 15-minute living circle be configured?"),
        ("assistant", "Configured within the 15-minute living circle."),
    ]
    assert messages[1].sources[0]["display_text"] == table.display_text
    assert "file_id" not in payload["sources"][0]
    assert "page_start" not in payload["sources"][0]


def test_chat_endpoint_reuses_same_project_session_and_persists_multi_turn_messages():
    client, testing_session = make_client_with_session()
    with testing_session() as session:
        project, file, table = seed_project(session)
        project_id = project.id

    retrieval = FakeRetrievalService(
        [retrieval_with_context(file, table), retrieval_with_context(file, table)]
    )
    chat_client = FakeChatClient(["First answer", "Second answer"])
    client.app.dependency_overrides[get_chat_service] = override_chat_service_factory(
        retrieval, chat_client
    )

    first = client.post(
        f"/api/projects/{project_id}/chat",
        json={"question": "First question"},
    )
    session_id = first.json()["session_id"]
    second = client.post(
        f"/api/projects/{project_id}/chat",
        json={"question": "Second question", "session_id": session_id},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["session_id"] == session_id

    with testing_session() as session:
        sessions = list(session.scalars(select(ChatSession).order_by(ChatSession.id)))
        messages = list(session.scalars(select(ChatMessage).order_by(ChatMessage.id)))

    assert [chat_session.id for chat_session in sessions] == [session_id]
    assert [(message.session_id, message.role, message.content) for message in messages] == [
        (session_id, "user", "First question"),
        (session_id, "assistant", "First answer"),
        (session_id, "user", "Second question"),
        (session_id, "assistant", "Second answer"),
    ]


def test_chat_endpoint_creates_new_session_when_requested_session_is_invalid_or_other_project():
    client, testing_session = make_client_with_session()
    with testing_session() as session:
        project, file, table = seed_project(session, name="Project A")
        other_project, _, _ = seed_project(session, name="Project B")
        foreign_session = ChatSession(project_id=other_project.id)
        session.add(foreign_session)
        session.commit()
        project_id = project.id
        foreign_session_id = foreign_session.id

    retrieval = FakeRetrievalService(
        [retrieval_with_context(file, table), retrieval_with_context(file, table)]
    )
    chat_client = FakeChatClient(["Fresh answer", "Other-project answer"])
    client.app.dependency_overrides[get_chat_service] = override_chat_service_factory(
        retrieval, chat_client
    )

    invalid = client.post(
        f"/api/projects/{project_id}/chat",
        json={"question": "Invalid session", "session_id": 999999},
    )
    foreign = client.post(
        f"/api/projects/{project_id}/chat",
        json={"question": "Foreign session", "session_id": foreign_session_id},
    )

    assert invalid.status_code == 200
    assert foreign.status_code == 200
    assert invalid.json()["session_id"] != 999999
    assert foreign.json()["session_id"] not in {foreign_session_id, invalid.json()["session_id"]}


def test_chat_endpoint_returns_no_evidence_answer_when_retrieval_has_no_context():
    client, testing_session = make_client_with_session()
    with testing_session() as session:
        project, _file, _table = seed_project(session)
        project_id = project.id

    retrieval = FakeRetrievalService([retrieval_without_context()])
    chat_client = FakeChatClient(["should not be used"])
    client.app.dependency_overrides[get_chat_service] = override_chat_service_factory(
        retrieval, chat_client
    )

    response = client.post(
        f"/api/projects/{project_id}/chat",
        json={"question": "Is there parking data?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"] == NO_EVIDENCE_ANSWER
    assert payload["sources"] == []
    assert isinstance(payload["session_id"], int)
    assert chat_client.calls == []


def test_debug_retrieve_endpoint_returns_retrieval_trace_and_schema_shaped_sources():
    client, testing_session = make_client_with_session()
    with testing_session() as session:
        project, file, table = seed_project(session)
        project_id = project.id

    grouped_results = [
        GroupedResult(
            group_key=f"target:{table.id}",
            object_id=table.id,
            hits=[],
            max_score=0.91,
            average_score=0.91,
            hit_count=1,
            metadata_bonus=0.02,
            final_score=1.02,
        )
    ]
    retrieval = FakeRetrievalService([retrieval_with_context(file, table, grouped_results=grouped_results)])
    client.app.dependency_overrides[get_chat_service] = override_chat_service_factory(
        retrieval, FakeChatClient()
    )

    response = client.post(
        f"/api/projects/{project_id}/debug/retrieve",
        json={"question": "Facilities?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["sources"][0] == {
        "object_id": table.id,
        "display_text": "Table 2 Community service facility requirements",
        "file_name": "community-plan.pdf",
        "page": 8,
        "heading_path": ["Chapter 2", "2.1 Service standards"],
        "object_type": "table_object",
        "caption": "Table 2 Community service facility requirements",
    }
    assert payload["contexts"][0]["object_type"] == "table_object"
    assert payload["contexts"][0]["caption"] == "Table 2 Community service facility requirements"
    assert payload["retrieval_trace"]["grouped_results"][0]["group_key"] == f"target:{table.id}"
