"""Private trading journal API.

All routes require the Bearer JWT session guard in ``main.py`` and additionally
resolve a concrete ``User`` via ``get_current_user``. Every query is scoped to
``TradeJournal.user_id == current_user.id`` — a caller can never read, edit or
delete another user's notes, even with a guessed row id.
"""

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.journal import TradeJournal
from app.models.user import User
from app.schemas.journal import (
    TradeJournalCreate,
    TradeJournalResponse,
    TradeJournalUpdate,
)

router = APIRouter(prefix="/journal", tags=["Private Trading Journal"])


def _owned_entry(
    db: Session, user_id, entry_id: int
) -> TradeJournal:
    """Fetch a journal row only if it belongs to ``user_id``."""
    entry = db.scalars(
        select(TradeJournal).where(
            TradeJournal.id == entry_id,
            TradeJournal.user_id == user_id,
        )
    ).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Journal entry not found")
    return entry


@router.get("", response_model=List[TradeJournalResponse])
def list_journal_entries(
    limit: int = Query(100, ge=1, le=500, description="Max entries to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List the authenticated user's journal entries, newest first."""
    stmt = (
        select(TradeJournal)
        .where(TradeJournal.user_id == current_user.id)
        .order_by(TradeJournal.created_at.desc(), TradeJournal.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(stmt).all())


@router.post(
    "", response_model=TradeJournalResponse, status_code=status.HTTP_201_CREATED
)
def create_journal_entry(
    payload: TradeJournalCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a journal entry owned by the authenticated user."""
    entry = TradeJournal(**payload.model_dump(), user_id=current_user.id)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


@router.get("/{entry_id}", response_model=TradeJournalResponse)
def get_journal_entry(
    entry_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return one of the authenticated user's journal entries."""
    return _owned_entry(db, current_user.id, entry_id)


@router.patch("/{entry_id}", response_model=TradeJournalResponse)
def update_journal_entry(
    entry_id: int,
    payload: TradeJournalUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Partially update one of the authenticated user's journal entries."""
    entry = _owned_entry(db, current_user.id, entry_id)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(entry, field, value)
    if changes:
        db.commit()
        db.refresh(entry)
    return entry


@router.delete("/{entry_id}")
def delete_journal_entry(
    entry_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete one of the authenticated user's journal entries."""
    entry = _owned_entry(db, current_user.id, entry_id)
    db.delete(entry)
    db.commit()
    return {"success": True, "id": entry_id}
