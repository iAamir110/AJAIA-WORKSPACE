import re
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import Document


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


@pytest.fixture()
def db_session_factory(tmp_path: Path):
    db_file = tmp_path / "test_docs.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_engine,
    )
    Base.metadata.create_all(bind=test_engine)

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield TestingSessionLocal
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def _make_client() -> TestClient:
    return TestClient(app, base_url="https://testserver")


def _register_and_login(client: TestClient, name: str, email: str, password: str = "StrongPass123") -> None:
    page = client.get("/register")
    csrf = _extract_csrf(page.text)
    resp = client.post(
        "/register",
        data={
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": password,
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303


def test_create_document(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "User One", "u1@example.com")
        resp = client.post("/api/documents", json={"title": "My First Doc"})
        assert resp.status_code == 201
        data = resp.json()
        assert data["title"] == "My First Doc"
        assert data["content"] == ""


def test_list_documents(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "User One", "u2@example.com")
        client.post("/api/documents", json={"title": "Doc A"})
        client.post("/api/documents", json={"title": "Doc B"})
        resp = client.get("/api/documents")
        assert resp.status_code == 200
        titles = {d["title"] for d in resp.json()}
        assert titles == {"Doc A", "Doc B"}


def test_open_own_document(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "User One", "u3@example.com")
        doc_id = client.post("/api/documents", json={"title": "Readable"}).json()["id"]
        api_resp = client.get(f"/api/documents/{doc_id}")
        assert api_resp.status_code == 200
        page_resp = client.get(f"/documents/{doc_id}")
        assert page_resp.status_code == 200
        assert "Readable" in page_resp.text


def test_update_document_content_and_persistence(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "User One", "u4@example.com")
        doc_id = client.post("/api/documents", json={"title": "Notes"}).json()["id"]
        html_content = "<p><strong>Hello</strong> World</p>"
        resp = client.patch(f"/api/documents/{doc_id}", json={"content": html_content})
        assert resp.status_code == 200
        assert resp.json()["content"] == html_content

    # Verify persistence in a brand new database session
    with db_session_factory() as new_db:
        persisted = new_db.scalar(select(Document).where(Document.id == doc_id))
        assert persisted is not None
        assert persisted.content == html_content


def test_rename_document(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "User One", "u5@example.com")
        doc_id = client.post("/api/documents", json={"title": "Old Title"}).json()["id"]
        resp = client.patch(f"/api/documents/{doc_id}", json={"title": "New Title"})
        assert resp.status_code == 200
        assert resp.json()["title"] == "New Title"


def test_delete_document(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "User One", "u6@example.com")
        doc_id = client.post("/api/documents", json={"title": "To Delete"}).json()["id"]
        del_resp = client.delete(f"/api/documents/{doc_id}")
        assert del_resp.status_code == 204
        assert client.get(f"/api/documents/{doc_id}").status_code == 404


def test_unauthenticated_cannot_access_documents(db_session_factory) -> None:
    with _make_client() as client:
        assert client.get("/api/documents").status_code == 401
        assert client.post("/api/documents", json={"title": "No"}).status_code == 401
        assert client.get("/documents/1", follow_redirects=False).status_code == 303


def test_other_user_cannot_read_update_or_delete(db_session_factory) -> None:
    with _make_client() as owner_client, _make_client() as other_client:
        _register_and_login(owner_client, "Owner", "owner@example.com")
        _register_and_login(other_client, "Other", "other@example.com")

        doc_id = owner_client.post("/api/documents", json={"title": "Private"}).json()["id"]

        assert other_client.get(f"/api/documents/{doc_id}").status_code == 403
        assert other_client.patch(f"/api/documents/{doc_id}", json={"title": "Hacked"}).status_code == 403
        assert other_client.delete(f"/api/documents/{doc_id}").status_code == 403
