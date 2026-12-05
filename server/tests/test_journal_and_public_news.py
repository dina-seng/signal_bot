"""Focused tests for the private journal API and the public news feed."""

from datetime import datetime, timedelta, timezone
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_session_token
from app.main import app
from app.models import (
    NewsEvent,
    TradeJournal,
    User,
)  # registers every mapped class on Base.metadata
from app.api.deps import get_news_provider


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    class _NoopProvider:
        is_live_provider = False

        async def fetch_events(self, **kwargs):
            return []

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_news_provider] = lambda: _NoopProvider()
    try:
        yield TestClient(app), TestingSessionLocal
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _make_user(db, telegram_id: int, admin: bool = False) -> User:
    user = User(
        id=uuid.uuid4(),
        telegram_id=telegram_id,
        username=f"trader{telegram_id}",
        is_admin=admin,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_session_token(str(user.id), user.is_admin)}"}


def test_journal_requires_bearer_jwt(client):
    api, _ = client
    response = api.get("/api/v1/journal")
    assert response.status_code == 401


def test_journal_crud_and_strict_owner_scoping(client):
    api, Session = client
    db = Session()
    owner = _make_user(db, 1001)
    stranger = _make_user(db, 1002)
    owner_id = str(owner.id)
    stranger_id = str(stranger.id)
    db.close()

    created = api.post(
        "/api/v1/journal",
        headers=_headers(owner),
        json={
            "symbol": "XAU/USD",
            "direction": "LONG",
            "entry_price": 2340.5,
            "exit_price": 2352.0,
            "pnl_percent": 1.25,
            "strategy": "SMC",
            "emotion": "Focused",
            "notes": "Clean MSS entry",
        },
    )
    assert created.status_code == 201, created.text
    entry = created.json()
    assert entry["user_id"] == owner_id
    assert entry["direction"] == "LONG"

    entry_id = entry["id"]
    assert api.get(f"/api/v1/journal/{entry_id}", headers=_headers(stranger)).status_code == 404
    assert api.patch(
        f"/api/v1/journal/{entry_id}",
        headers=_headers(stranger),
        json={"notes": "tampered"},
    ).status_code == 404
    assert api.delete(
        f"/api/v1/journal/{entry_id}", headers=_headers(stranger)
    ).status_code == 404

    own_list = api.get("/api/v1/journal", headers=_headers(owner)).json()
    assert [row["id"] for row in own_list] == [entry_id]
    assert api.get("/api/v1/journal", headers=_headers(stranger)).json() == []

    updated = api.patch(
        f"/api/v1/journal/{entry_id}",
        headers=_headers(owner),
        json={"exit_price": 2360.0, "pnl_percent": 2.0},
    )
    assert updated.status_code == 200
    assert updated.json()["pnl_percent"] == 2.0

    assert api.delete(f"/api/v1/journal/{entry_id}", headers=_headers(owner)).status_code == 200
    assert api.get(f"/api/v1/journal/{entry_id}", headers=_headers(owner)).status_code == 404
    assert stranger_id != owner_id


def test_public_news_feed_is_unauthenticated_and_maps_db_events(client):
    api, Session = client
    db = Session()
    db.add(
        NewsEvent(
            currency="USD",
            event_name="Non-Farm Payrolls",
            impact="HIGH",
            scheduled_time=datetime.now(timezone.utc) + timedelta(days=1),
            forecast="175K",
            previous="185K",
        )
    )
    db.commit()
    db.close()

    response = api.get("/api/v1/news/feed")
    assert response.status_code == 200
    payload = response.json()
    assert payload["source"] == "database"
    assert payload["count"] == 1
    item = payload["items"][0]
    assert item["title"] == "Non-Farm Payrolls"
    assert item["impact"] == "HIGH"
    assert item["source"] == "database"
