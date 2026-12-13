from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import Document, DocumentShare, User
from app.security import (
    get_or_create_csrf_token,
    require_current_user,
    require_current_user_api,
    verify_csrf_token,
)
from app.services.importer import MAX_FILE_SIZE, extract_html_from_upload

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")
settings = get_settings()


class DocumentCreate(BaseModel):
    title: str = Field(default="Untitled Document", min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Title cannot be empty")
        return cleaned


class DocumentUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    content: Optional[str] = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Title cannot be empty")
        return cleaned


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    content: str
    owner_id: int
    created_at: datetime
    updated_at: datetime


def _get_document_with_role(db: Session, doc_id: int, user_id: int) -> tuple[Document, str]:
    """Fetch a document and the user's role ('owner', 'editor', 'viewer'), or raise 404/403."""
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    if doc.owner_id == user_id:
        return doc, "owner"
    share = db.scalar(
        select(DocumentShare).where(
            DocumentShare.document_id == doc_id,
            DocumentShare.user_id == user_id,
        )
    )
    if share is not None:
        return doc, share.permission
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You do not have permission to access this document",
    )


def _get_owned_document(db: Session, doc_id: int, user_id: int) -> Document:
    """Fetch a document owned by user_id or raise 404/403."""
    doc, role = _get_document_with_role(db, doc_id, user_id)
    if role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the document owner can perform this action",
        )
    return doc


@router.post("/documents/create")
async def create_document_page(
    request: Request,
    csrf_token: str = Form(""),
    current_user: User = Depends(require_current_user),
    db: Session = Depends(get_db),
):
    """Create a new document from the dashboard and redirect to the editor."""
    if not verify_csrf_token(request, csrf_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")

    doc = Document(title="Untitled Document", content="", owner_id=current_user.id)
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return RedirectResponse(url=f"/documents/{doc.id}", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/documents/{doc_id}", response_class=HTMLResponse)
async def editor_page(
    doc_id: int,
    request: Request,
    current_user: User = Depends(require_current_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Render the rich text editor for an owned or shared document."""
    doc, role = _get_document_with_role(db, doc_id, current_user.id)
    return templates.TemplateResponse(
        request=request,
        name="editor.html",
        context={
            "app_name": settings.APP_NAME,
            "user": current_user,
            "document": doc,
            "role": role,
            "csrf_token": get_or_create_csrf_token(request),
        },
    )


@router.post("/documents/{doc_id}/rename")
async def rename_document_page(
    doc_id: int,
    request: Request,
    title: str = Form(""),
    csrf_token: str = Form(""),
    current_user: User = Depends(require_current_user),
    db: Session = Depends(get_db),
):
    """Rename an owned document from the dashboard."""
    if not verify_csrf_token(request, csrf_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")

    doc = _get_owned_document(db, doc_id, current_user.id)
    clean_title = title.strip()
    if clean_title and len(clean_title) <= 200:
        doc.title = clean_title
        doc.updated_at = datetime.now(timezone.utc)
        db.commit()
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/documents/{doc_id}/delete")
async def delete_document_page(
    doc_id: int,
    request: Request,
    csrf_token: str = Form(""),
    current_user: User = Depends(require_current_user),
    db: Session = Depends(get_db),
):
    """Delete an owned document from the dashboard."""
    if not verify_csrf_token(request, csrf_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")

    doc = _get_owned_document(db, doc_id, current_user.id)
    db.delete(doc)
    db.commit()
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/api/documents", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def api_create_document(
    payload: DocumentCreate = DocumentCreate(),
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> Document:
    """Create a new document via JSON API."""
    doc = Document(title=payload.title, content="", owner_id=current_user.id)
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


@router.get("/api/documents", response_model=list[DocumentOut])
async def api_list_documents(
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> list[Document]:
    """List documents owned by the current user."""
    return list(
        db.scalars(
            select(Document)
            .where(Document.owner_id == current_user.id)
            .order_by(Document.updated_at.desc())
        ).all()
    )


@router.get("/api/documents/{doc_id}", response_model=DocumentOut)
async def api_get_document(
    doc_id: int,
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> Document:
    """Get a single owned or shared document by ID."""
    doc, _role = _get_document_with_role(db, doc_id, current_user.id)
    return doc


@router.patch("/api/documents/{doc_id}", response_model=DocumentOut)
async def api_update_document(
    doc_id: int,
    payload: DocumentUpdate,
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> Document:
    """Update title and/or content of an owned or editor-shared document."""
    doc, role = _get_document_with_role(db, doc_id, current_user.id)
    if role not in ("owner", "editor"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewers cannot edit this document",
        )
    if payload.title is not None:
        doc.title = payload.title
    if payload.content is not None:
        doc.content = payload.content
    doc.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(doc)
    return doc


@router.post("/api/documents/import", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def api_import_document(
    file: UploadFile = File(...),
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> Document:
    """Import a .txt, .md, or .docx file into a new owned document."""
    data = await file.read(MAX_FILE_SIZE + 1)
    try:
        title, clean_html = extract_html_from_upload(file.filename, data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    doc = Document(title=title, content=clean_html, owner_id=current_user.id)
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


@router.delete("/api/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def api_delete_document(
    doc_id: int,
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> Response:
    """Delete an owned document."""
    doc = _get_owned_document(db, doc_id, current_user.id)
    db.delete(doc)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
