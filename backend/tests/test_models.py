import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base, enable_sqlite_foreign_keys
from app.models import ChatMessage, ChatSession, KnowledgeObject, Project, ProjectFile
from app.repositories import (
    create_file,
    create_project,
    fetch_object_detail,
    fetch_project_object,
    insert_objects_bulk,
    list_project_files,
    list_project_objects,
    update_file_status,
)


def make_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    return Session(engine)


def test_models_persist_relationships_and_json_metadata():
    session = make_session()
    project = Project(name="西安老旧社区更新")
    file = ProjectFile(
        project=project,
        filename="plan.pdf",
        path="/tmp/plan.pdf",
        file_type="pdf",
        page_count=42,
        status="ready",
    )
    parent = KnowledgeObject(
        project=project,
        file=file,
        object_type="parent",
        display_text="第三章 规划策略",
        embedding_text="第三章 规划策略",
        page_start=17,
        page_end=24,
        heading_path=["第三章 规划策略"],
        object_metadata={"level": 1},
    )
    child = KnowledgeObject(
        project=project,
        file=file,
        object_type="child",
        display_text="3.2 用地布局",
        embedding_text="3.2 用地布局 居住用地与公共服务设施",
        page_start=18,
        page_end=20,
        heading_path=["第三章 规划策略", "3.2 用地布局"],
        parent=parent,
        object_metadata={"tokens": 128},
    )
    chat_session = ChatSession(project=project)
    message = ChatMessage(
        session=chat_session,
        role="assistant",
        content="建议优先完善公共服务设施。",
        sources=[
            {
                "object_id": "obj-1",
                "page_start": 18,
                "display_text": "3.2 用地布局",
            }
        ],
    )

    session.add_all([project, file, parent, child, chat_session, message])
    session.commit()

    assert file.project_id == project.id
    assert child.parent_id == parent.id
    assert child.heading_path == ["第三章 规划策略", "3.2 用地布局"]
    assert message.sources[0]["page_start"] == 18
    assert project.files[0].filename == "plan.pdf"
    assert parent.children[0].display_text == "3.2 用地布局"
    assert chat_session.messages[0].content == "建议优先完善公共服务设施。"
    assert child.object_metadata["tokens"] == 128


def test_repository_helpers_create_update_list_and_fetch_records():
    session = make_session()

    project = create_project(session, "西安规划知识库")
    file = create_file(
        session,
        project_id=project.id,
        filename="strategy.pdf",
        path="/data/strategy.pdf",
        file_type="pdf",
        page_count=30,
    )
    update_file_status(session, file.id, "indexed")
    objects = insert_objects_bulk(
        session,
        [
            {
                "project_id": project.id,
                "file_id": file.id,
                "object_type": "parent",
                "display_text": "第三章 规划策略",
                "embedding_text": "第三章 规划策略",
                "page_start": 17,
                "page_end": 24,
                "heading_path": ["第三章 规划策略"],
            },
            {
                "project_id": project.id,
                "file_id": file.id,
                "object_type": "child",
                "display_text": "3.2 用地布局",
                "embedding_text": "3.2 用地布局",
                "page_start": 18,
                "page_end": 20,
                "heading_path": ["第三章 规划策略", "3.2 用地布局"],
                "object_metadata": {"kind": "section"},
            },
        ],
    )

    files = list_project_files(session, project.id)
    children = list_project_objects(session, project.id, object_type="child")
    detail = fetch_object_detail(session, objects[1].id)

    assert files[0].status == "indexed"
    assert children == [objects[1]]
    assert detail.object_metadata["kind"] == "section"


def test_sqlite_foreign_keys_reject_missing_parent_object():
    session = make_session()
    project = create_project(session, "西安规划知识库")
    file = create_file(
        session,
        project_id=project.id,
        filename="strategy.pdf",
        path="/data/strategy.pdf",
        file_type="pdf",
    )
    orphan = KnowledgeObject(
        project_id=project.id,
        file_id=file.id,
        object_type="child",
        display_text="orphan",
        embedding_text="orphan",
        parent_id=999,
    )

    session.add(orphan)
    with pytest.raises(IntegrityError):
        session.commit()


def test_list_project_objects_can_filter_root_objects_only():
    session = make_session()
    project = create_project(session, "西安规划知识库")
    file = create_file(
        session,
        project_id=project.id,
        filename="strategy.pdf",
        path="/data/strategy.pdf",
        file_type="pdf",
    )
    parent = KnowledgeObject(
        project_id=project.id,
        file_id=file.id,
        object_type="parent",
        display_text="root",
        embedding_text="root",
    )
    child = KnowledgeObject(
        project_id=project.id,
        file_id=file.id,
        object_type="child",
        display_text="child",
        embedding_text="child",
        parent=parent,
    )
    session.add_all([parent, child])
    session.commit()

    all_objects = list_project_objects(session, project.id)
    root_objects = list_project_objects(session, project.id, root_only=True)

    assert all_objects == [parent, child]
    assert root_objects == [parent]


def test_deleting_project_cascades_to_owned_records():
    session = make_session()
    project = Project(name="西安规划知识库")
    file = ProjectFile(
        project=project,
        filename="strategy.pdf",
        path="/data/strategy.pdf",
        file_type="pdf",
    )
    parent = KnowledgeObject(
        project=project,
        file=file,
        object_type="parent",
        display_text="root",
        embedding_text="root",
    )
    child = KnowledgeObject(
        project=project,
        file=file,
        object_type="child",
        display_text="child",
        embedding_text="child",
        parent=parent,
    )
    chat_session = ChatSession(project=project)
    message = ChatMessage(session=chat_session, role="user", content="hello")
    session.add_all([project, file, parent, child, chat_session, message])
    session.commit()

    session.delete(project)
    session.commit()

    assert session.query(ProjectFile).count() == 0
    assert session.query(KnowledgeObject).count() == 0
    assert session.query(ChatSession).count() == 0
    assert session.query(ChatMessage).count() == 0


def test_json_columns_persist_in_place_mutation():
    session = make_session()
    project = Project(name="西安规划知识库")
    file = ProjectFile(
        project=project,
        filename="strategy.pdf",
        path="/data/strategy.pdf",
        file_type="pdf",
    )
    obj = KnowledgeObject(
        project=project,
        file=file,
        object_type="parent",
        display_text="root",
        embedding_text="root",
        heading_path=["第三章"],
        object_metadata={"level": 1},
    )
    chat_session = ChatSession(project=project)
    message = ChatMessage(
        session=chat_session,
        role="assistant",
        content="answer",
        sources=[{"page_start": 18}],
    )
    session.add_all([project, file, obj, chat_session, message])
    session.commit()

    obj.heading_path.append("3.2 用地布局")
    obj.object_metadata["tokens"] = 128
    message.sources.append({"page_start": 20})
    session.commit()
    session.refresh(obj)
    session.refresh(message)

    assert obj.heading_path == ["第三章", "3.2 用地布局"]
    assert obj.object_metadata["tokens"] == 128
    assert message.sources[1]["page_start"] == 20


def test_fetch_project_object_returns_none_for_wrong_project():
    session = make_session()
    project = create_project(session, "西安规划知识库")
    other_project = create_project(session, "其他项目")
    file = create_file(
        session,
        project_id=project.id,
        filename="strategy.pdf",
        path="/data/strategy.pdf",
        file_type="pdf",
    )
    obj = insert_objects_bulk(
        session,
        [
            {
                "project_id": project.id,
                "file_id": file.id,
                "object_type": "parent",
                "display_text": "第三章 规划策略",
                "embedding_text": "第三章 规划策略",
            }
        ],
    )[0]

    assert fetch_project_object(session, project.id, obj.id) == obj
    assert fetch_project_object(session, other_project.id, obj.id) is None
