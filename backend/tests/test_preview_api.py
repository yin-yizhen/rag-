from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, enable_sqlite_foreign_keys, get_session
from app.main import create_app
from app.repositories import create_file, create_project, insert_objects_bulk


def make_client_with_session(_tmp_path: Path):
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
    return TestClient(app), testing_session


def seed_preview_objects(testing_session):
    with testing_session() as session:
        project = create_project(session, "Preview project")
        other_project = create_project(session, "Other project")
        file_a = create_file(
            session,
            project_id=project.id,
            filename="plan-a.pdf",
            path="/data/plan-a.pdf",
            file_type="pdf",
            page_count=8,
        )
        file_b = create_file(
            session,
            project_id=project.id,
            filename="plan-b.pdf",
            path="/data/plan-b.pdf",
            file_type="pdf",
            page_count=3,
        )
        create_file(
            session,
            project_id=other_project.id,
            filename="other.pdf",
            path="/data/other.pdf",
            file_type="pdf",
        )
        parent, child, table, appendix = insert_objects_bulk(
            session,
            [
                {
                    "project_id": project.id,
                    "file_id": file_a.id,
                    "object_type": "parent_chunk",
                    "display_text": "Chapter 1 Project background",
                    "embedding_text": "Chapter 1 Project background",
                    "page_start": 1,
                    "page_end": 3,
                    "heading_path": ["Chapter 1 Project background"],
                    "object_metadata": {"level": 1},
                },
                {
                    "project_id": project.id,
                    "file_id": file_a.id,
                    "object_type": "paragraph_chunk",
                    "display_text": "The site renewal area includes older blocks.",
                    "embedding_text": "site renewal older blocks public services",
                    "page_start": 2,
                    "page_end": 2,
                    "heading_path": ["Chapter 1 Project background", "1.1 Context"],
                    "object_metadata": {"tokens": 9},
                },
                {
                    "project_id": project.id,
                    "file_id": file_b.id,
                    "object_type": "table_object",
                    "display_text": "Table 1 Facility coverage",
                    "embedding_text": "facility coverage table",
                    "page_start": 5,
                    "page_end": 6,
                    "heading_path": ["Chapter 2 Current conditions"],
                    "object_metadata": {"rows": 3},
                },
                {
                    "project_id": project.id,
                    "file_id": file_b.id,
                    "object_type": "paragraph_chunk",
                    "display_text": "Appendix note",
                    "embedding_text": "appendix note",
                    "page_start": 8,
                    "page_end": 8,
                    "heading_path": ["Appendix"],
                },
            ],
        )
        child.parent_id = parent.id
        child.target_object_id = table.id
        session.commit()
        return {
            "project_id": project.id,
            "other_project_id": other_project.id,
            "file_a_id": file_a.id,
            "file_b_id": file_b.id,
            "parent_id": parent.id,
            "child_id": child.id,
            "table_id": table.id,
            "appendix_id": appendix.id,
        }


def seed_cross_project_links(testing_session):
    with testing_session() as session:
        project = create_project(session, "Preview project")
        other_project = create_project(session, "Other project")
        file_a = create_file(
            session,
            project_id=project.id,
            filename="plan-a.pdf",
            path="/data/plan-a.pdf",
            file_type="pdf",
        )
        file_b = create_file(
            session,
            project_id=other_project.id,
            filename="plan-b.pdf",
            path="/data/plan-b.pdf",
            file_type="pdf",
        )
        other_parent, other_target, child = insert_objects_bulk(
            session,
            [
                {
                    "project_id": other_project.id,
                    "file_id": file_b.id,
                    "object_type": "parent_chunk",
                    "display_text": "Other project parent",
                    "embedding_text": "Other project parent",
                },
                {
                    "project_id": other_project.id,
                    "file_id": file_b.id,
                    "object_type": "table_object",
                    "display_text": "Other project target",
                    "embedding_text": "Other project target",
                },
                {
                    "project_id": project.id,
                    "file_id": file_a.id,
                    "object_type": "paragraph_chunk",
                    "display_text": "Project A child with inconsistent links",
                    "embedding_text": "Project A child with inconsistent links",
                },
            ],
        )
        child.parent_id = other_parent.id
        child.target_object_id = other_target.id
        session.commit()
        return {
            "child_id": child.id,
            "other_parent_id": other_parent.id,
            "other_target_id": other_target.id,
        }


def object_ids(response):
    return [item["id"] for item in response.json()]


def test_project_objects_returns_object_summaries(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    ids = seed_preview_objects(testing_session)

    response = client.get(f"/api/projects/{ids['project_id']}/objects")

    assert response.status_code == 200
    assert object_ids(response) == [
        ids["parent_id"],
        ids["child_id"],
        ids["table_id"],
        ids["appendix_id"],
    ]
    first = response.json()[0]
    assert first["object_type"] == "parent_chunk"
    assert first["display_text"] == "Chapter 1 Project background"
    assert first["page_start"] == 1
    assert first["heading_path"] == ["Chapter 1 Project background"]
    assert first["metadata"] == {"level": 1}
    assert "object_metadata" not in first


def test_project_objects_filters_by_type_file_page_and_heading(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    ids = seed_preview_objects(testing_session)
    base_url = f"/api/projects/{ids['project_id']}/objects"

    by_type = client.get(base_url, params={"object_type": "paragraph_chunk"})
    by_file = client.get(base_url, params={"file_id": ids["file_b_id"]})
    by_page = client.get(base_url, params={"page": 5})
    by_heading = client.get(base_url, params={"heading": "Current"})

    assert by_type.status_code == 200
    assert object_ids(by_type) == [ids["child_id"], ids["appendix_id"]]
    assert by_file.status_code == 200
    assert object_ids(by_file) == [ids["table_id"], ids["appendix_id"]]
    assert by_page.status_code == 200
    assert object_ids(by_page) == [ids["table_id"]]
    assert by_heading.status_code == 200
    assert object_ids(by_heading) == [ids["table_id"]]


def test_project_objects_returns_404_for_missing_project(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    seed_preview_objects(testing_session)

    response = client.get("/api/projects/999999/objects")

    assert response.status_code == 404


def test_project_objects_file_filter_is_project_scoped(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    ids = seed_preview_objects(testing_session)

    response = client.get(
        f"/api/projects/{ids['other_project_id']}/objects",
        params={"file_id": ids["file_a_id"]},
    )

    assert response.status_code == 200
    assert response.json() == []


def test_object_detail_returns_text_metadata_and_link_ids(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    ids = seed_preview_objects(testing_session)

    response = client.get(f"/api/objects/{ids['child_id']}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == ids["child_id"]
    assert payload["object_type"] == "paragraph_chunk"
    assert payload["display_text"] == "The site renewal area includes older blocks."
    assert payload["embedding_text"] == "site renewal older blocks public services"
    assert payload["page_start"] == 2
    assert payload["page_end"] == 2
    assert payload["heading_path"] == ["Chapter 1 Project background", "1.1 Context"]
    assert payload["parent_id"] == ids["parent_id"]
    assert payload["target_object_id"] == ids["table_id"]
    assert payload["metadata"] == {"tokens": 9}


def test_object_detail_includes_linked_parent_and_target_summaries(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    ids = seed_preview_objects(testing_session)

    response = client.get(f"/api/objects/{ids['child_id']}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["linked_parent"] == {
        "id": ids["parent_id"],
        "object_type": "parent_chunk",
        "display_text": "Chapter 1 Project background",
    }
    assert payload["linked_target"] == {
        "id": ids["table_id"],
        "object_type": "table_object",
        "display_text": "Table 1 Facility coverage",
    }


def test_object_detail_does_not_leak_cross_project_parent_id(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    ids = seed_cross_project_links(testing_session)

    response = client.get(f"/api/objects/{ids['child_id']}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["parent_id"] is None
    assert payload["linked_parent"] is None
    assert ids["other_parent_id"] not in payload.values()


def test_object_detail_does_not_leak_cross_project_target_object_id(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    ids = seed_cross_project_links(testing_session)

    response = client.get(f"/api/objects/{ids['child_id']}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["target_object_id"] is None
    assert payload["linked_target"] is None
    assert ids["other_target_id"] not in payload.values()


def test_object_detail_returns_404_for_missing_id(tmp_path):
    client, testing_session = make_client_with_session(tmp_path)
    seed_preview_objects(testing_session)

    response = client.get("/api/objects/999999")

    assert response.status_code == 404
