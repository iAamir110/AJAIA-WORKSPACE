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
from app.services.importer import sanitize_html


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


@pytest.fixture()
def db_session_factory(tmp_path: Path):
    db_file = tmp_path / "test_nav_fmt.db"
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


def _register_and_login(client: TestClient, name: str, email: str) -> None:
    page = client.get("/register")
    csrf = _extract_csrf(page.text)
    resp = client.post(
        "/register",
        data={
            "name": name,
            "email": email,
            "password": "StrongPass123",
            "confirm_password": "StrongPass123",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303


def test_dashboard_navigation_filtering(db_session_factory) -> None:
    with _make_client() as alice, _make_client() as bob:
        _register_and_login(alice, "Alice", "alice_nav@example.com")
        _register_and_login(bob, "Bob", "bob_nav@example.com")

        alice_doc = alice.post("/api/documents", json={"title": "Alice Owned Doc"}).json()["id"]
        bob_doc = bob.post("/api/documents", json={"title": "Bob Shared Doc"}).json()["id"]
        bob.post(
            f"/api/documents/{bob_doc}/share",
            json={"email": "alice_nav@example.com", "permission": "editor"},
        )

        # Overview shows both
        ov = alice.get("/dashboard?view=overview")
        assert ov.status_code == 200
        assert "Alice Owned Doc" in ov.text
        assert "Bob Shared Doc" in ov.text

        # My Documents shows ONLY owned
        my = alice.get("/dashboard?view=my")
        assert my.status_code == 200
        assert "Alice Owned Doc" in my.text
        assert "Bob Shared Doc" not in my.text

        # Shared With Me shows ONLY shared
        sh = alice.get("/dashboard?view=shared")
        assert sh.status_code == 200
        assert "Bob Shared Doc" in sh.text
        assert "Alice Owned Doc" not in sh.text


def test_selection_formatting_persistence_and_sanitization(db_session_factory) -> None:
    formatted_html = (
        '<p><span style="font-family: Georgia; font-size: 24px; color: rgb(108, 99, 255); '
        'background-color: rgb(254, 240, 138);"><strong>WorkSpace</strong></span> '
        'is a collaborative document editor.</p>'
    )
    with _make_client() as client:
        _register_and_login(client, "Writer", "writer_fmt@example.com")
        doc_id = client.post("/api/documents", json={"title": "Formatted Doc"}).json()["id"]
        resp = client.patch(f"/api/documents/{doc_id}", json={"content": formatted_html})
        assert resp.status_code == 200
        assert "font-size: 24px" in resp.json()["content"]
        assert "background-color: rgb(254, 240, 138)" in resp.json()["content"]

    with db_session_factory() as new_db:
        doc = new_db.scalar(select(Document).where(Document.id == doc_id))
        assert doc is not None
        assert doc.content == formatted_html

    # Sanitization preserves safe styles but strips scripts
    dirty = formatted_html + "<script>alert(1)</script>"
    cleaned = sanitize_html(dirty)
    assert "<script>" not in cleaned
    assert "font-size: 24px" in cleaned


def test_viewer_cannot_modify_formatted_content(db_session_factory) -> None:
    with _make_client() as owner, _make_client() as viewer:
        _register_and_login(owner, "Owner", "own_fmt@example.com")
        _register_and_login(viewer, "Viewer", "vw_fmt@example.com")

        doc_id = owner.post("/api/documents", json={"title": "Locked Doc"}).json()["id"]
        owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "vw_fmt@example.com", "permission": "viewer"},
        )
        assert viewer.patch(f"/api/documents/{doc_id}", json={"content": "<p>Tamper</p>"}).status_code == 403
