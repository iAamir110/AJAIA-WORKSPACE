from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Document, DocumentShare, User
from app.security import require_current_user_api

router = APIRouter()


class ShareCreate(BaseModel):
    email: EmailStr
    permission: Literal["editor", "viewer"]


class ShareUpdate(BaseModel):
    permission: Literal["editor", "viewer"]


class ShareOut(BaseModel):
    id: int
    document_id: int
    user_id: int
    user_name: str
    user_email: str
    permission: str
    created_at: datetime


class SharedDocumentOut(BaseModel):
    id: int
    title: str
    owner_name: str
    permission: str
    updated_at: datetime


def _require_owner(db: Session, doc_id: int, user_id: int) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    if doc.owner_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the document owner can manage sharing",
        )
    return doc


@router.get("/api/documents/shared-with-me", response_model=list[SharedDocumentOut])
async def list_shared_with_me(
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> list[SharedDocumentOut]:
    """List documents shared with the current user."""
    rows = db.execute(
        select(Document, DocumentShare.permission, User.name)
        .join(DocumentShare, DocumentShare.document_id == Document.id)
        .join(User, User.id == Document.owner_id)
        .where(DocumentShare.user_id == current_user.id)
        .order_by(Document.updated_at.desc())
    ).all()

    return [
        SharedDocumentOut(
            id=doc.id,
            title=doc.title,
            owner_name=owner_name,
            permission=perm,
            updated_at=doc.updated_at,
        )
        for doc, perm, owner_name in rows
    ]


@router.post("/api/documents/{doc_id}/share", response_model=ShareOut, status_code=status.HTTP_201_CREATED)
async def share_document(
    doc_id: int,
    payload: ShareCreate,
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> ShareOut:
    """Grant a registered user editor or viewer access to an owned document."""
    doc = _require_owner(db, doc_id, current_user.id)
    target_email = payload.email.strip().lower()

    if target_email == current_user.email.lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot share a document with yourself",
        )

    recipient = db.scalar(select(User).where(User.email == target_email))
    if recipient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No registered user found with that email",
        )

    existing = db.scalar(
        select(DocumentShare).where(
            DocumentShare.document_id == doc.id,
            DocumentShare.user_id == recipient.id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document is already shared with this user",
        )

    share = DocumentShare(
        document_id=doc.id,
        user_id=recipient.id,
        permission=payload.permission,
    )
    db.add(share)
    db.commit()
    db.refresh(share)

    return ShareOut(
        id=share.id,
        document_id=share.document_id,
        user_id=recipient.id,
        user_name=recipient.name,
        user_email=recipient.email,
        permission=share.permission,
        created_at=share.created_at,
    )


@router.get("/api/documents/{doc_id}/shares", response_model=list[ShareOut])
async def list_document_shares(
    doc_id: int,
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> list[ShareOut]:
    """List all collaborators for an owned document."""
    _require_owner(db, doc_id, current_user.id)
    rows = db.execute(
        select(DocumentShare, User)
        .join(User, User.id == DocumentShare.user_id)
        .where(DocumentShare.document_id == doc_id)
        .order_by(DocumentShare.created_at.asc())
    ).all()

    return [
        ShareOut(
            id=share.id,
            document_id=share.document_id,
            user_id=user.id,
            user_name=user.name,
            user_email=user.email,
            permission=share.permission,
            created_at=share.created_at,
        )
        for share, user in rows
    ]


@router.patch("/api/documents/{doc_id}/shares/{share_id}", response_model=ShareOut)
async def update_share_permission(
    doc_id: int,
    share_id: int,
    payload: ShareUpdate,
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> ShareOut:
    """Update a collaborator's permission level."""
    _require_owner(db, doc_id, current_user.id)
    share = db.scalar(
        select(DocumentShare).where(
            DocumentShare.id == share_id,
            DocumentShare.document_id == doc_id,
        )
    )
    if share is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share record not found")

    share.permission = payload.permission
    db.commit()
    db.refresh(share)
    recipient = db.get(User, share.user_id)

    return ShareOut(
        id=share.id,
        document_id=share.document_id,
        user_id=share.user_id,
        user_name=recipient.name if recipient else "",
        user_email=recipient.email if recipient else "",
        permission=share.permission,
        created_at=share.created_at,
    )


@router.delete("/api/documents/{doc_id}/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_share(
    doc_id: int,
    share_id: int,
    current_user: User = Depends(require_current_user_api),
    db: Session = Depends(get_db),
) -> Response:
    """Revoke a collaborator's access to an owned document."""
    _require_owner(db, doc_id, current_user.id)
    share = db.scalar(
        select(DocumentShare).where(
            DocumentShare.id == share_id,
            DocumentShare.document_id == doc_id,
        )
    )
    if share is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share record not found")

    db.delete(share)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
