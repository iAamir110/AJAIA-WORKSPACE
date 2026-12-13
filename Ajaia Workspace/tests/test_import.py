import io
import re
from collections.abc import Generator
from pathlib import Path

import docx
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
    db_file = tmp_path / "test_import.db"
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


def _build_docx_bytes(paragraphs: list[tuple[str, str | None]]) -> bytes:
    doc = docx.Document()
    for text, style in paragraphs:
        p = doc.add_paragraph(text, style=style) if style else doc.add_paragraph(text)
        _ = p
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_import_txt_success(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "txt@example.com")
        resp = client.post(
            "/api/documents/import",
            files={"file": ("notes.txt", b"First paragraph.\n\nSecond line\ncontinued.", "text/plain")},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["title"] == "notes"
        assert "<p>First paragraph.</p>" in data["content"]
        assert "<br>" in data["content"]


def test_import_markdown_success(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "md@example.com")
        md_bytes = b"# Heading\n\nSome **bold** and *italic* text.\n\n- Item 1\n- Item 2\n"
        resp = client.post(
            "/api/documents/import",
            files={"file": ("readme.md", md_bytes, "text/markdown")},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["title"] == "readme"
        assert "<h1>Heading</h1>" in data["content"]
        assert "<strong>bold</strong>" in data["content"]
        assert "<em>italic</em>" in data["content"]
        assert "<li>Item 1</li>" in data["content"]


def test_import_docx_success(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "docx@example.com")
        docx_bytes = _build_docx_bytes([("Title", "Heading 1"), ("Body text", None)])
        resp = client.post(
            "/api/documents/import",
            files={"file": ("report.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["title"] == "report"
        assert "<h1>Title</h1>" in data["content"]
        assert "<p>Body text</p>" in data["content"]


def test_import_unsupported_extension_rejected(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "badext@example.com")
        resp = client.post(
            "/api/documents/import",
            files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
        )
        assert resp.status_code == 400


def test_import_oversized_file_rejected(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "big@example.com")
        oversized = b"a" * (5 * 1024 * 1024 + 1)
        resp = client.post(
            "/api/documents/import",
            files={"file": ("huge.txt", oversized, "text/plain")},
        )
        assert resp.status_code == 400


def test_import_unauthenticated_rejected(db_session_factory) -> None:
    with _make_client() as client:
        resp = client.post(
            "/api/documents/import",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert resp.status_code == 401


def test_import_empty_file_rejected(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "empty@example.com")
        resp = client.post(
            "/api/documents/import",
            files={"file": ("empty.txt", b"", "text/plain")},
        )
        assert resp.status_code == 400


def test_import_malformed_docx_rejected(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "malformed@example.com")
        resp = client.post(
            "/api/documents/import",
            files={"file": ("broken.docx", b"not-a-zip-docx", "application/octet-stream")},
        )
        assert resp.status_code == 400


def test_imported_document_ownership_and_persistence(db_session_factory) -> None:
    with _make_client() as owner_client, _make_client() as other_client:
        _register_and_login(owner_client, "Owner", "own_imp@example.com")
        _register_and_login(other_client, "Other", "oth_imp@example.com")

        resp = owner_client.post(
            "/api/documents/import",
            files={"file": ("secret.txt", b"Private content", "text/plain")},
        )
        assert resp.status_code == 201
        doc_id = resp.json()["id"]

        assert other_client.get(f"/api/documents/{doc_id}").status_code == 403
        assert owner_client.get(f"/documents/{doc_id}").status_code == 200

    with db_session_factory() as new_db:
        doc = new_db.scalar(select(Document).where(Document.id == doc_id))
        assert doc is not None
        assert "Private content" in doc.content


def test_imported_html_sanitizes_scripts(db_session_factory) -> None:
    with _make_client() as client:
        _register_and_login(client, "Importer", "xss@example.com")
        xss_md = b"# Safe\n\n<script>alert('xss')</script>\n\n<img src=x onerror=alert(1)>\n"
        resp = client.post(
            "/api/documents/import",
            files={"file": ("xss.md", xss_md, "text/markdown")},
        )
        assert resp.status_code == 201
        content = resp.json()["content"]
        assert "<script>" not in content
        assert "alert('xss')" not in content
        assert "onerror" not in content
