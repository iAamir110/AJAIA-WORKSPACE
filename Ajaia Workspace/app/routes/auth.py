from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import Document, DocumentShare, User
from app.security import (
    get_current_user,
    get_or_create_csrf_token,
    hash_password,
    refresh_session,
    require_current_user,
    verify_csrf_token,
    verify_password,
)

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")
settings = get_settings()
_email_adapter = TypeAdapter(EmailStr)


@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request) -> HTMLResponse:
    """Render the registration form."""
    return templates.TemplateResponse(
        request=request,
        name="register.html",
        context={
            "app_name": settings.APP_NAME,
            "csrf_token": get_or_create_csrf_token(request),
            "errors": [],
            "form_data": {"name": "", "email": ""},
        },
    )


@router.post("/register", response_class=HTMLResponse)
async def register_submit(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
    confirm_password: str = Form(""),
    csrf_token: str = Form(""),
    db: Session = Depends(get_db),
):
    """Validate and create a new user account."""
    if not verify_csrf_token(request, csrf_token):
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "app_name": settings.APP_NAME,
                "csrf_token": get_or_create_csrf_token(request),
                "errors": ["Invalid or missing CSRF token. Please try again."],
                "form_data": {"name": name, "email": email},
            },
            status_code=status.HTTP_403_FORBIDDEN,
        )

    errors: list[str] = []
    clean_name = name.strip()
    clean_email = email.strip().lower()

    if not clean_name:
        errors.append("Full name is required.")
    if not clean_email:
        errors.append("Email address is required.")
    else:
        try:
            _email_adapter.validate_python(clean_email)
        except ValidationError:
            errors.append("Please enter a valid email address.")

    if len(password) < 8:
        errors.append("Password must be at least 8 characters long.")
    if password != confirm_password:
        errors.append("Passwords do not match.")

    if not errors:
        existing = db.scalar(select(User).where(User.email == clean_email))
        if existing is not None:
            errors.append("An account with this email already exists.")

    if errors:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "app_name": settings.APP_NAME,
                "csrf_token": get_or_create_csrf_token(request),
                "errors": errors,
                "form_data": {"name": clean_name, "email": clean_email},
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    user = User(
        name=clean_name,
        email=clean_email,
        password_hash=hash_password(password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    refresh_session(request, user.id)
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    """Render the login form."""
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "app_name": settings.APP_NAME,
            "csrf_token": get_or_create_csrf_token(request),
            "error": None,
            "email": "",
        },
    )


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    csrf_token: str = Form(""),
    db: Session = Depends(get_db),
):
    """Authenticate user credentials and establish session."""
    if not verify_csrf_token(request, csrf_token):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "app_name": settings.APP_NAME,
                "csrf_token": get_or_create_csrf_token(request),
                "error": "Invalid or missing CSRF token. Please try again.",
                "email": email,
            },
            status_code=status.HTTP_403_FORBIDDEN,
        )

    clean_email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == clean_email))

    if user is None or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "app_name": settings.APP_NAME,
                "csrf_token": get_or_create_csrf_token(request),
                "error": "Invalid email or password.",
                "email": clean_email,
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    refresh_session(request, user.id)
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/logout")
async def logout_submit(
    request: Request,
    csrf_token: str = Form(""),
):
    """Clear the user session and redirect to login."""
    if not verify_csrf_token(request, csrf_token):
        return RedirectResponse(url="/login", status_code=status.HTTP_403_FORBIDDEN)

    request.session.clear()
    return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    view: Literal["overview", "my", "shared"] = Query("overview"),
    current_user: User = Depends(require_current_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Render the protected dashboard with backend-filtered document views."""
    owned_docs = db.scalars(
        select(Document)
        .where(Document.owner_id == current_user.id)
        .order_by(Document.updated_at.desc())
    ).all()
    shared_rows = db.execute(
        select(Document, DocumentShare.permission, User.name)
        .join(DocumentShare, DocumentShare.document_id == Document.id)
        .join(User, User.id == Document.owner_id)
        .where(DocumentShare.user_id == current_user.id)
        .order_by(Document.updated_at.desc())
    ).all()
    all_shared = [
        {
            "id": doc.id,
            "title": doc.title,
            "owner_name": owner_name,
            "permission": perm,
            "updated_at": doc.updated_at,
        }
        for doc, perm, owner_name in shared_rows
    ]

    documents = owned_docs if view in ("overview", "my") else []
    shared_documents = all_shared if view in ("overview", "shared") else []

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "app_name": settings.APP_NAME,
            "user": current_user,
            "active_view": view,
            "documents": documents,
            "shared_documents": shared_documents,
            "total_owned_count": len(owned_docs),
            "total_shared_count": len(all_shared),
            "csrf_token": get_or_create_csrf_token(request),
        },
    )
