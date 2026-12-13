import re
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, get_db
from app.main import app


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


@pytest.fixture()
def db_session_factory(tmp_path: Path):
    db_file = tmp_path / "test_shares.db"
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


def test_owner_can_share_and_appears_on_dashboard(db_session_factory) -> None:
    with _make_client() as owner, _make_client() as recipient:
        _register_and_login(owner, "Aamir", "aamir_s@example.com")
        _register_and_login(recipient, "Ali", "ali_s@example.com")

        doc_id = owner.post("/api/documents", json={"title": "Shared Plan"}).json()["id"]
        share_resp = owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "ali_s@example.com", "permission": "editor"},
        )
        assert share_resp.status_code == 201
        assert share_resp.json()["permission"] == "editor"

        shared_list = recipient.get("/api/documents/shared-with-me").json()
        assert len(shared_list) == 1
        assert shared_list[0]["title"] == "Shared Plan"
        assert shared_list[0]["owner_name"] == "Aamir"

        dash = recipient.get("/dashboard")
        assert dash.status_code == 200
        assert "Shared Plan" in dash.text


def test_shared_editor_permissions(db_session_factory) -> None:
    with _make_client() as owner, _make_client() as editor:
        _register_and_login(owner, "Owner", "own_ed@example.com")
        _register_and_login(editor, "Editor", "ed@example.com")

        doc_id = owner.post("/api/documents", json={"title": "Collab Doc"}).json()["id"]
        owner.post(f"/api/documents/{doc_id}/share", json={"email": "ed@example.com", "permission": "editor"})

        assert editor.get(f"/api/documents/{doc_id}").status_code == 200
        upd = editor.patch(f"/api/documents/{doc_id}", json={"content": "<p>Edited</p>"})
        assert upd.status_code == 200
        assert upd.json()["content"] == "<p>Edited</p>"
        assert editor.delete(f"/api/documents/{doc_id}").status_code == 403


def test_shared_viewer_permissions(db_session_factory) -> None:
    with _make_client() as owner, _make_client() as viewer:
        _register_and_login(owner, "Owner", "own_vw@example.com")
        _register_and_login(viewer, "Viewer", "vw@example.com")

        doc_id = owner.post("/api/documents", json={"title": "Read Only Doc"}).json()["id"]
        owner.post(f"/api/documents/{doc_id}/share", json={"email": "vw@example.com", "permission": "viewer"})

        assert viewer.get(f"/api/documents/{doc_id}").status_code == 200
        assert viewer.patch(f"/api/documents/{doc_id}", json={"content": "<p>Hack</p>"}).status_code == 403
        assert viewer.delete(f"/api/documents/{doc_id}").status_code == 403


def test_non_owner_cannot_manage_collaborators(db_session_factory) -> None:
    with _make_client() as owner, _make_client() as editor, _make_client() as third:
        _register_and_login(owner, "Owner", "own_mgr@example.com")
        _register_and_login(editor, "Editor", "ed_mgr@example.com")
        _register_and_login(third, "Third", "third@example.com")

        doc_id = owner.post("/api/documents", json={"title": "Team Doc"}).json()["id"]
        share_id = owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "ed_mgr@example.com", "permission": "editor"},
        ).json()["id"]

        assert editor.get(f"/api/documents/{doc_id}/shares").status_code == 403
        assert editor.post(f"/api/documents/{doc_id}/share", json={"email": "third@example.com", "permission": "viewer"}).status_code == 403
        assert editor.patch(f"/api/documents/{doc_id}/shares/{share_id}", json={"permission": "viewer"}).status_code == 403
        assert editor.delete(f"/api/documents/{doc_id}/shares/{share_id}").status_code == 403


def test_owner_can_revoke_access_and_recipient_loses_access(db_session_factory) -> None:
    with _make_client() as owner, _make_client() as editor:
        _register_and_login(owner, "Owner", "own_rev@example.com")
        _register_and_login(editor, "Editor", "ed_rev@example.com")

        doc_id = owner.post("/api/documents", json={"title": "Revoke Doc"}).json()["id"]
        share_id = owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "ed_rev@example.com", "permission": "editor"},
        ).json()["id"]

        assert editor.get(f"/api/documents/{doc_id}").status_code == 200
        assert owner.delete(f"/api/documents/{doc_id}/shares/{share_id}").status_code == 204
        assert editor.get(f"/api/documents/{doc_id}").status_code == 403


def test_sharing_validation_rules(db_session_factory) -> None:
    with _make_client() as owner, _make_client() as other:
        _register_and_login(owner, "Owner", "own_val@example.com")
        _register_and_login(other, "Other", "oth_val@example.com")

        doc_id = owner.post("/api/documents", json={"title": "Val Doc"}).json()["id"]

        # Self-share rejected
        assert owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "own_val@example.com", "permission": "editor"},
        ).status_code == 400

        # Invalid permission rejected
        assert owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "oth_val@example.com", "permission": "admin"},
        ).status_code == 422

        # Duplicate share rejected
        assert owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "oth_val@example.com", "permission": "viewer"},
        ).status_code == 201
        assert owner.post(
            f"/api/documents/{doc_id}/share",
            json={"email": "oth_val@example.com", "permission": "editor"},
        ).status_code == 409


def test_unauthenticated_cannot_access_sharing_endpoints(db_session_factory) -> None:
    with _make_client() as client:
        assert client.get("/api/documents/shared-with-me").status_code == 401
        assert client.post("/api/documents/1/share", json={"email": "a@b.com", "permission": "viewer"}).status_code == 401
        assert client.get("/api/documents/1/shares").status_code == 401
        assert client.patch("/api/documents/1/shares/1", json={"permission": "viewer"}).status_code == 401
        assert client.delete("/api/documents/1/shares/1").status_code == 401
