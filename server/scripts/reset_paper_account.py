#!/usr/bin/env python3
"""Month 1 fresh start: surgically wipe paper-trading history and reset balance.

Wipes ONLY paper-trading / signal history and sets every virtual account to
exactly $1,000.00. Historical OHLCV data in the `candles` table is NEVER touched
(the bot needs it to compute indicators when it wakes up).

Usage (run from the repo root, or from server/ with `python scripts/...`):

    python server/scripts/reset_paper_account.py            # DRY RUN: print plan only
    python server/scripts/reset_paper_account.py --confirm  # APPLY the reset

The `--confirm` flag is mandatory. Without it no writes are performed.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

# Make `app.*` importable whether this is launched from the repo root or server/.
SERVER_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(SERVER_ROOT)
if SERVER_ROOT not in sys.path:
    sys.path.insert(0, SERVER_ROOT)

# `settings` is instantiated at import time in app.core.config, so load .env
# files first. Real environment variables always win (override=False).
try:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(REPO_ROOT, ".env"), override=False)
    load_dotenv(os.path.join(SERVER_ROOT, ".env"), override=False)
except ImportError:  # python-dotenv is optional; pydantic-settings still reads .env
    pass

from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core.config import settings  # noqa: E402

# --------------------------------------------------------------------------- #
# Reset configuration
# --------------------------------------------------------------------------- #

TARGET_BALANCE = 1000.00

# Tables whose rows are deleted for a clean Month 1.
# IMPORTANT: there is NO separate `positions` table in this schema. Open and
# pending positions are rows in `paper_trades` with status OPEN,
# PARTIALLY_CLOSED or PENDING. Deleting all paper_trades removes them too.
TABLES_TO_WIPE = (
    "paper_trades",           # all trades + every open/pending position
    "account_transactions",   # historical balance-change ledger
    "signals",                # historical scan results / signal history
    "signal_candidates",      # historical evaluated setups from scans
    "executed_signal_setups", # dedupe ledger tied to old signals/trades
)

# Tables that must never be modified by this script.
PROTECTED_TABLES = frozenset({"candles"})

# After clearing the old ledger, write one fresh opening deposit of $1,000.00 so
# the new ledger starts at a known, auditable state. Set to False to leave the
# ledger completely empty.
WRITE_OPENING_LEDGER_ENTRY = True


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def build_engine():
    """Build an engine from DATABASE_URL (settings/env/.env), Neon-safe."""
    url = settings.DATABASE_URL
    if not url:
        raise RuntimeError("DATABASE_URL is empty. Set it in the environment or server/.env.")
    # Render/Heroku-style URLs are rejected by SQLAlchemy 2.x.
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return create_engine(url, pool_pre_ping=True, pool_recycle=300)


def masked_url(url: str) -> str:
    """Show the target DB without leaking its password in logs."""
    try:
        parts = urlsplit(url)
        if parts.password is None:
            return url
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        user = parts.username or ""
        netloc = f"{user}:***@{host}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except Exception:
        return "<unparseable DATABASE_URL>"


def table_exists(conn, name: str) -> bool:
    return inspect(conn).has_table(name)


def count_rows(conn, name: str) -> int:
    """Count rows in a hardcoded table name (never user input)."""
    return int(conn.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar_one())


def reset_balances(conn) -> tuple[int, list[int]]:
    """Set every virtual account to exactly $1,000.00; insert one if none exist.

    Returns (number_of_accounts_updated, list_of_account_ids).
    """
    if not table_exists(conn, "virtual_accounts"):
        raise RuntimeError("virtual_accounts table is missing; cannot reset the balance.")

    now = datetime.now(timezone.utc)
    account_ids = [
        int(row)
        for row in conn.execute(
            text("SELECT id FROM virtual_accounts ORDER BY id ASC")
        ).scalars().all()
    ]

    amount = {"amt": TARGET_BALANCE, "now": now}

    if account_ids:
        result = conn.execute(
            text(
                """
                UPDATE virtual_accounts
                   SET initial_balance = :amt,
                       balance         = :amt,
                       equity          = :amt,
                       margin_used     = 0.0,
                       free_margin     = :amt,
                       updated_at      = :now
                """
            ),
            amount,
        )
        updated = int(result.rowcount)

        # Ensure at least one active account exists so the bot's
        # get_or_create_default_account() never re-creates a $10,000 account.
        active = int(
            conn.execute(
                text("SELECT COUNT(*) FROM virtual_accounts WHERE is_active = True")
            ).scalar_one()
        )
        if active == 0:
            conn.execute(
                text("UPDATE virtual_accounts SET is_active = True WHERE id = :id"),
                {"id": account_ids[0]},
            )
    else:
        # No account record at all: create the primary one at exactly $1,000.00.
        conn.execute(
            text(
                """
                INSERT INTO virtual_accounts
                    (name, initial_balance, balance, equity, margin_used,
                     free_margin, currency, leverage, is_active, created_at, updated_at)
                VALUES
                    ('Primary Virtual Account', :amt, :amt, :amt, 0.0,
                     :amt, 'USD', 100, True, :now, :now)
                """
            ),
            amount,
        )
        account_ids = [
            int(
                conn.execute(
                    text("SELECT id FROM virtual_accounts ORDER BY id DESC LIMIT 1")
                ).scalar_one()
            )
        ]
        updated = 0

    if WRITE_OPENING_LEDGER_ENTRY and account_ids and table_exists(conn, "account_transactions"):
        conn.execute(
            text(
                """
                INSERT INTO account_transactions
                    (account_id, transaction_type, amount, balance_after, description, created_at)
                VALUES
                    (:aid, 'DEPOSIT', :amt, :amt, :desc, :now)
                """
            ),
            {
                "aid": account_ids[0],
                "amt": TARGET_BALANCE,
                "desc": "Month 1 reset - starting balance",
                "now": now,
            },
        )

    return updated or len(account_ids), account_ids


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def print_plan(conn=None) -> None:
    print("=" * 72)
    print("MONTH 1 PAPER ACCOUNT RESET")
    print("=" * 72)
    print(f"Database       : {masked_url(settings.DATABASE_URL)}")
    print(f"Target balance : ${TARGET_BALANCE:,.2f}")
    print()
    print("Rows that WOULD be deleted:")
    for name in TABLES_TO_WIPE:
        if conn is None:
            print(f"  - {name}")
            continue
        if table_exists(conn, name):
            print(f"  - {name:<24} {count_rows(conn, name):>8,} row(s)")
        else:
            print(f"  - {name:<24} {'table absent - skipped':>22}")
    print()
    print("Balance action : UPDATE/INSERT virtual_accounts -> "
          "balance=equity=free_margin=initial_balance=$1,000.00, margin_used=0.0")
    print("Preserved      : candles (NEVER deleted) + structure_events, "
          "liquidity_events, news_events")

    if conn is not None and table_exists(conn, "virtual_accounts"):
        print()
        print("Accounts before reset:")
        rows = conn.execute(
            text("SELECT id, name, balance FROM virtual_accounts ORDER BY id ASC")
        ).all()
        if rows:
            for row in rows:
                print(f"  - #{row[0]} {row[1]}: ${float(row[2]):,.2f}")
        else:
            print("  (none - one account will be inserted)")
    if conn is not None and table_exists(conn, "candles"):
        print(f"\nCandles preserved: {count_rows(conn, 'candles'):,}")
    print()


def dry_run() -> int:
    engine = build_engine()
    try:
        with engine.connect() as conn:
            print_plan(conn)
    except Exception as exc:
        print(f"WARNING: could not inspect the database for the dry run: {exc}", file=sys.stderr)
        print_plan()
    finally:
        engine.dispose()

    print("-" * 72)
    print("DRY RUN ONLY - NO CHANGES WERE MADE.")
    print("To apply the reset, re-run with the --confirm flag:")
    print("    python server/scripts/reset_paper_account.py --confirm")
    print("-" * 72)
    return 0


def execute_reset() -> int:
    engine = build_engine()
    try:
        # A single transaction: any failure rolls everything back.
        with engine.begin() as conn:
            candles_before = count_rows(conn, "candles") if table_exists(conn, "candles") else 0

            deleted: dict[str, int] = {}
            for name in TABLES_TO_WIPE:
                if not table_exists(conn, name):
                    print(f"  ! {name}: table absent - skipped")
                    continue
                result = conn.execute(text(f"DELETE FROM {name}"))
                deleted[name] = int(result.rowcount)
                print(f"  x {name}: deleted {deleted[name]:,} row(s)")

            updated, account_ids = reset_balances(conn)
            print(f"  ~ virtual_accounts: {updated} account(s) set to "
                  f"${TARGET_BALANCE:,.2f} (id(s): {account_ids})")

            # Hard safety assertion: deleting candles is never allowed.
            candles_after = count_rows(conn, "candles") if table_exists(conn, "candles") else 0
            if candles_after < candles_before:
                raise RuntimeError(
                    f"Candle count DROPPED from {candles_before:,} to {candles_after:,}. "
                    "Rolling back - candles must never be deleted."
                )
            print(f"  = candles: {candles_after:,} row(s) intact "
                  f"({candles_after - candles_before:+,} since start)")
        # commit happens here
    except Exception as exc:
        print(f"\nERROR: reset FAILED and was rolled back: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print("\n" + "=" * 72)
    print(f"RESET COMPLETE - paper history cleared, balance = ${TARGET_BALANCE:,.2f}.")
    print("Historical candles were preserved.")
    print("=" * 72)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Surgically wipe paper-trading history and reset balance to $1,000.00."
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required to actually apply changes. Without it, only a dry run is printed.",
    )
    args = parser.parse_args()

    # Refuse to run if a protected table was accidentally added to the wipe list.
    overlap = PROTECTED_TABLES.intersection(TABLES_TO_WIPE)
    if overlap:
        raise SystemExit(f"SAFETY ABORT: protected table(s) in wipe list: {sorted(overlap)}")

    if not args.confirm:
        return dry_run()

    print("CONFIRMED: applying Month 1 reset...\n")
    return execute_reset()


if __name__ == "__main__":
    raise SystemExit(main())
