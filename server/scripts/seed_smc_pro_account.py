"""Create the dedicated SMC_PRO paper account once.

Idempotent: if ``smc_pro_paper`` already exists, it is left untouched.
The account is created explicitly with a $1,000 deposit; the strategy routing
layer never creates or funds accounts on its own.

Usage (from the repository root or ``server/``)::

    python server/scripts/seed_smc_pro_account.py
"""

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_ROOT = REPO_ROOT / "server"
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from sqlalchemy import select  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from app.models.paper import AccountTransaction, VirtualAccount  # noqa: E402
from app.schemas.paper_trading import VirtualAccountCreate  # noqa: E402
from app.services.paper_trading.account_manager import VirtualAccountManager  # noqa: E402

ACCOUNT_NAME = "smc_pro_paper"
INITIAL_BALANCE = 1000.0
CURRENCY = "USD"
LEVERAGE = 100


def main() -> int:
    db = SessionLocal()
    try:
        existing = db.scalars(
            select(VirtualAccount).where(VirtualAccount.name == ACCOUNT_NAME)
        ).first()
        if existing is not None:
            print(
                f"SKIP: '{ACCOUNT_NAME}' already exists (id={existing.id}, "
                f"balance={existing.balance:.2f}). No changes made."
            )
            return 0

        primary_id = db.scalars(
            select(VirtualAccount.id).order_by(VirtualAccount.id.asc()).limit(1)
        ).first()
        if primary_id is None:
            raise RuntimeError("No primary virtual account exists; seed it before this script.")

        account = VirtualAccountManager().create_account(
            db,
            VirtualAccountCreate(
                name=ACCOUNT_NAME,
                initial_balance=INITIAL_BALANCE,
                currency=CURRENCY,
                leverage=LEVERAGE,
            ),
        )
        account.is_active = True
        db.commit()
        db.refresh(account)

        deposit = db.scalars(
            select(AccountTransaction).where(
                AccountTransaction.account_id == account.id,
                AccountTransaction.transaction_type == "DEPOSIT",
            )
        ).first()
        if deposit is None:
            raise RuntimeError("DEPOSIT ledger row was not created for the new account.")

        print(f"CREATED account '{ACCOUNT_NAME}' id={account.id}")
        print(
            f"  balance={account.balance:.2f} {account.currency} "
            f"leverage={account.leverage} is_active={account.is_active}"
        )
        print(
            f"  DEPOSIT ledger #{deposit.id}: {deposit.amount:.2f} "
            f"(balance_after={deposit.balance_after:.2f})"
        )
        print(f"  primary account id={primary_id}; new id={account.id}")
        if account.id <= primary_id:
            raise RuntimeError(
                "New account id must exceed the primary account id to avoid "
                "hijacking default-account routing."
            )
        print("OK: new id > primary id; default routing remains the primary account.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
