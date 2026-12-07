"""Role-based access control (RBAC) tests for paper-trading and mutating endpoints."""

import uuid
from datetime import datetime, timezone

import pytest

from app.core.config import settings
from app.core.security import create_session_token
from app.models.candle import Candle
from app.models.paper import PaperTrade
from app.models.user import User
from app.schemas.paper_trading import PaperOrderCreate
from app.schemas.signal import SignalDirection
from app.services.paper_trading import PaperTradingService


def _make_user(db, telegram_id: int, *, is_admin: bool) -> User:
    user = User(
        id=uuid.uuid4(),
        telegram_id=telegram_id,
        username=f"user_{telegram_id}",
        first_name="Admin" if is_admin else "Subscriber",
        is_admin=is_admin,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _auth_headers(user: User, *, claim_admin: bool | None = None) -> dict:
    admin_flag = user.is_admin if claim_admin is None else claim_admin
    token = create_session_token(str(user.id), is_admin=admin_flag)
    return {"Authorization": f"Bearer {token}"}


def _seed_open_trade(db) -> PaperTrade:
    now = datetime.now(timezone.utc)
    db.add(
        Candle(
            symbol="XAU/USD",
            timeframe="15m",
            timestamp=now,
            open=3590.0,
            high=3595.0,
            low=3585.0,
            close=3590.0,
            volume=100.0,
        )
    )
    db.commit()
    service = PaperTradingService()
    return service.place_order(
        db=db,
        order=PaperOrderCreate(
            symbol="XAU/USD",
            direction=SignalDirection.BUY,
            order_type="MARKET",
            position_size=0.01,
            stop_loss=3560.0,
            take_profit_1=3680.0,
        ),
    )


def test_close_position_requires_admin(client, test_db_session, monkeypatch):
    """Subscriber JWT gets 403 (position stays OPEN); admin JWT gets 200."""
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    subscriber = _make_user(test_db_session, 1001, is_admin=False)
    admin = _make_user(test_db_session, 1002, is_admin=True)
    trade = _seed_open_trade(test_db_session)

    close_body = {"close_ratio": 1.0, "exit_reason": "MANUAL_CLOSE_DASHBOARD"}
    close_url = f"/api/v1/paper/positions/{trade.id}/close"

    # Unauthenticated -> 401
    unauth = client.post(close_url, json=close_body)
    assert unauth.status_code == 401

    # Normal subscriber -> 403 Forbidden, trade untouched
    sub_res = client.post(close_url, json=close_body, headers=_auth_headers(subscriber))
    assert sub_res.status_code == 403, sub_res.text
    trade_row = test_db_session.get(PaperTrade, trade.id)
    assert trade_row is not None
    assert trade_row.status == "OPEN"
    assert trade_row.exit_reason is None

    # DB-truth check: even if JWT claims admin=True, DB is_admin=False still gets 403
    forged_claim_res = client.post(
        close_url,
        json=close_body,
        headers=_auth_headers(subscriber, claim_admin=True),
    )
    assert forged_claim_res.status_code == 403

    # Admin -> 200 OK, trade closed
    admin_res = client.post(close_url, json=close_body, headers=_auth_headers(admin))
    assert admin_res.status_code == 200, admin_res.text
    payload = admin_res.json()
    assert payload["status"] == "CLOSED"
    assert payload["exit_reason"] == "MANUAL_CLOSE_DASHBOARD"


def test_subscriber_jwt_rejected_even_when_auth_disabled(client, test_db_session):
    """If a non-admin Bearer JWT is sent, require_admin still returns 403."""
    subscriber = _make_user(test_db_session, 2001, is_admin=False)
    trade = _seed_open_trade(test_db_session)

    res = client.post(
        f"/api/v1/paper/positions/{trade.id}/close",
        json={"close_ratio": 1.0, "exit_reason": "MANUAL_CLOSE_DASHBOARD"},
        headers=_auth_headers(subscriber),
    )
    assert res.status_code == 403


def test_all_mutating_endpoints_reject_non_admin_and_allow_admin(
    client, test_db_session, monkeypatch
):
    """Every mutating paper/dashboard/system endpoint returns 403 for subscribers."""
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    subscriber = _make_user(test_db_session, 3001, is_admin=False)
    admin = _make_user(test_db_session, 3002, is_admin=True)
    trade = _seed_open_trade(test_db_session)

    sub_headers = _auth_headers(subscriber)
    admin_headers = _auth_headers(admin)

    mutating_cases = [
        ("POST", "/api/v1/paper/account/create", {"name": "Extra", "initial_balance": 5000.0}),
        ("POST", "/api/v1/paper/account/deposit", {"amount": 500.0, "description": "topup"}),
        ("POST", "/api/v1/paper/account/reset", {"initial_balance": 10000.0}),
        (
            "POST",
            "/api/v1/paper/orders",
            {
                "symbol": "XAU/USD",
                "direction": "BUY",
                "order_type": "MARKET",
                "position_size": 0.01,
                "stop_loss": 3560.0,
                "take_profit_1": 3680.0,
            },
        ),
        (
            "POST",
            "/api/v1/paper/orders/from-signal",
            {"signal_id": 999999, "symbol": "XAU/USD", "timeframe": "15m", "risk_percent": 5.0},
        ),
        ("PUT", f"/api/v1/paper/positions/{trade.id}/modify", {"stop_loss": 3570.0}),
        ("POST", f"/api/v1/paper/positions/{trade.id}/close", {"close_ratio": 1.0, "exit_reason": "MANUAL"}),
        ("POST", "/api/v1/paper/monitor/sync", {"XAU/USD": 3595.0}),
        ("POST", "/api/v1/telegram/broadcast", {"text": "test", "chat_id": "123", "parse_mode": "Markdown"}),
        ("POST", "/api/v1/telegram/command", {"command": "/help"}),
        ("POST", "/api/v1/telegram/scanner/trigger?timeframe=1h&broadcast=false&auto_trade=false", None),
        ("POST", "/api/v1/market/sync", {"symbol": "XAU/USD", "timeframe": "15m", "limit": 5}),
        ("POST", "/api/v1/news/sync", None),
        ("POST", "/api/v1/backtest/run", {"symbol": "XAU/USD", "timeframe": "1h"}),
        ("POST", "/api/v1/backtest/optimize", {"symbol": "XAU/USD", "timeframe": "1h"}),
        ("DELETE", "/api/v1/backtest/runs/999999", None),
    ]

    for method, path, body in mutating_cases:
        sub_res = client.request(method, path, json=body, headers=sub_headers)
        assert sub_res.status_code == 403, f"Expected 403 for subscriber on {method} {path}, got {sub_res.status_code}"

        admin_res = client.request(method, path, json=body, headers=admin_headers)
        assert admin_res.status_code not in (401, 403), (
            f"Admin should pass auth on {method} {path}, got {admin_res.status_code}: {admin_res.text}"
        )


def test_subscriber_retains_read_access_and_me_role(client, test_db_session, monkeypatch):
    """Subscribers keep GET access to dashboard/paper views and /auth/me exposes is_admin."""
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    subscriber = _make_user(test_db_session, 4001, is_admin=False)
    admin = _make_user(test_db_session, 4002, is_admin=True)
    _seed_open_trade(test_db_session)

    sub_headers = _auth_headers(subscriber)
    admin_headers = _auth_headers(admin)

    me_sub = client.get("/api/v1/auth/me", headers=sub_headers)
    assert me_sub.status_code == 200
    assert me_sub.json()["authenticated"] is True
    assert me_sub.json()["user"]["is_admin"] is False

    me_admin = client.get("/api/v1/auth/me", headers=admin_headers)
    assert me_admin.status_code == 200
    assert me_admin.json()["user"]["is_admin"] is True

    for path in (
        "/api/v1/paper/account",
        "/api/v1/paper/summary",
        "/api/v1/paper/positions",
        "/api/v1/paper/trades",
        "/api/v1/paper/performance",
        "/api/v1/paper/orb/performance",
        "/api/v1/dashboard/snapshot",
    ):
        res = client.get(path, headers=sub_headers)
        assert res.status_code == 200, f"Subscriber read failed on {path}: {res.status_code} {res.text}"

    # Presence heartbeat remains open to authenticated subscribers
    presence = client.post("/api/v1/market/presence", headers=sub_headers)
    assert presence.status_code == 200
