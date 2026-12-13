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
    assert match is not None, "CSRF token not found in HTML"
    return match.group(1)


@pytest.fixture()
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    db_file = tmp_path / "test_auth.db"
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
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def _register_user(
    client: TestClient,
    name: str = "Test User",
    email: str = "test@example.com",
    password: str = "StrongPass123",
    confirm_password: str = "StrongPass123",
):
    page = client.get("/register")
    csrf = _extract_csrf(page.text)
    return client.post(
        "/register",
        data={
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": confirm_password,
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )


def test_successful_registration(client: TestClient) -> None:
    response = _register_user(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard"


def test_duplicate_email_rejection(client: TestClient) -> None:
    _register_user(client, email="dup@example.com")
    response = _register_user(client, email="dup@example.com")
    assert response.status_code == 400
    assert "already exists" in response.text


def test_successful_login(client: TestClient) -> None:
    _register_user(client, email="login@example.com", password="Password123", confirm_password="Password123")
    page = client.get("/login")
    csrf = _extract_csrf(page.text)
    response = client.post(
        "/login",
        data={"email": "login@example.com", "password": "Password123", "csrf_token": csrf},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard"


def test_incorrect_password_rejection(client: TestClient) -> None:
    _register_user(client, email="wrong@example.com", password="Password123", confirm_password="Password123")
    page = client.get("/login")
    csrf = _extract_csrf(page.text)
    response = client.post(
        "/login",
        data={"email": "wrong@example.com", "password": "WrongPassword", "csrf_token": csrf},
        follow_redirects=False,
    )
    assert response.status_code == 401
    assert "Invalid email or password." in response.text


def test_dashboard_access_when_authenticated(client: TestClient) -> None:
    _register_user(client, name="Aamir", email="aamir_test@example.com")
    response = client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 200
    assert "Good morning, Aamir" in response.text
    assert "aamir_test@example.com" in response.text


def test_dashboard_access_rejected_when_unauthenticated(client: TestClient) -> None:
    response = client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_successful_logout(client: TestClient) -> None:
    _register_user(client, email="logout@example.com")
    dash = client.get("/dashboard")
    csrf = _extract_csrf(dash.text)
    response = client.post("/logout", data={"csrf_token": csrf}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_dashboard_access_rejected_after_logout(client: TestClient) -> None:
    _register_user(client, email="afterlogout@example.com")
    dash = client.get("/dashboard")
    csrf = _extract_csrf(dash.text)
    client.post("/logout", data={"csrf_token": csrf}, follow_redirects=False)
    after = client.get("/dashboard", follow_redirects=False)
    assert after.status_code == 303
    assert after.headers["location"] == "/login"
