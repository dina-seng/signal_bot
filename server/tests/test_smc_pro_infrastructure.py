"""Regression tests for multi-strategy isolation and the SMC_PRO engine."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.executed_setup import ExecutedSetup
from app.models.paper import PaperTrade
from app.models.signal import Signal
from app.schemas.paper_trading import VirtualAccountCreate
from app.services.paper_trading.account_manager import VirtualAccountManager
from app.services.paper_trading.order_executor import PaperOrderExecutor
from app.services.signals import lifecycle
from app.services.signals.signal_generator import SignalGenerator
from app.services.strategies.smc_pro_strategy import SMCProStrategy
from app.services.strategies.strategy_manager import StrategyManager


def _signal(db, name: str, strategy_name=None):
    signal = Signal(
        symbol="XAU/USD",
        timeframe="15m",
        direction="BUY",
        setup_score=80.0,
        entry_price=3000.0,
        stop_loss=2980.0,
        take_profit_1=3060.0,
        fingerprint=name,
        reasons=[],
        status="ACTIVE",
        strategy_name=strategy_name,
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    db.add(signal)
    db.commit()
    db.refresh(signal)
    return signal


def test_manager_registers_smc_sniper_and_orb_default_strategies():
    """SMC Sniper and US100 5m ORB are registered; SMC_PRO is research-only."""
    names = {s.name for s in StrategyManager().strategies}
    assert names == {"Strategy A (SMC Sniper)", "Strategy B (5m ORB Paper)"}
    assert "SMC_PRO" not in names


def test_setup_keys_are_namespaced_with_legacy_smc_default():
    ts = datetime(2026, 1, 1, tzinfo=timezone.utc)
    legacy = lifecycle.setup_key("XAU/USD", "15m", ts, "BUY")
    old_label = lifecycle.setup_key(
        "XAU/USD", "15m", ts, "BUY", "Strategy A (SMC Sniper)"
    )
    pro = lifecycle.setup_key("XAU/USD", "15m", ts, "BUY", "SMC_PRO")
    assert legacy == old_label
    assert legacy[-1] == "SMC"
    assert pro[-1] == "SMC_PRO"
    assert legacy != pro


def test_both_strategies_can_register_the_same_candle(test_db_session):
    ts = datetime(2026, 1, 1, tzinfo=timezone.utc)
    smc_signal = _signal(test_db_session, "ns_smc", "Strategy A (SMC Sniper)")
    pro_signal = _signal(test_db_session, "ns_pro", "SMC_PRO")

    first = lifecycle.register_executed_setup(test_db_session, smc_signal)
    second = lifecycle.register_executed_setup(test_db_session, pro_signal)
    test_db_session.commit()

    assert first is not None and second is not None
    assert first.strategy_name == "SMC"
    assert second.strategy_name == "SMC_PRO"
    assert len(test_db_session.scalars(select(ExecutedSetup)).all()) == 2
    assert lifecycle.is_setup_executed(test_db_session, smc_signal)
    assert lifecycle.is_setup_executed(test_db_session, pro_signal)


def test_account_routing_and_per_account_slot_are_independent(test_db_session):
    manager = VirtualAccountManager()
    smc_account = manager.resolve_account_for_strategy(test_db_session, None)
    # Accounts are explicitly created; the routing layer never funds or creates.
    pro_account = manager.create_account(
        test_db_session,
        VirtualAccountCreate(name="smc_pro_paper", initial_balance=10000.0),
    )
    assert manager.resolve_account_for_strategy(test_db_session, "SMC_PRO").id == pro_account.id
    assert smc_account.id != pro_account.id
    assert pro_account.name == "smc_pro_paper"

    executor = PaperOrderExecutor()

    def _open(account, symbol):
        test_db_session.add(
            PaperTrade(
                account_id=account.id,
                symbol=symbol,
                direction="BUY",
                order_type="MARKET",
                status="OPEN",
                entry_price=1.0,
                current_price=1.0,
                stop_loss=0.9,
                take_profit_1=1.3,
                initial_position_size=0.01,
                remaining_position_size=0.01,
                margin_used=0.0,
                opened_at=datetime.now(timezone.utc),
            )
        )
        test_db_session.commit()

    # SMC's open position occupies only its own account's slot; SMC_PRO can
    # still open one on its separate account.
    _open(smc_account, "XAU/USD")
    try:
        executor._assert_execution_slot_available(
            test_db_session, "GBP/USD", account_id=smc_account.id
        )
    except ValueError:
        pass
    else:
        raise AssertionError("per-account slot cap was not enforced")
    executor._assert_execution_slot_available(
        test_db_session, "GBP/USD", account_id=pro_account.id
    )

    # Once SMC_PRO also has a trade, both slots are independently occupied.
    _open(pro_account, "EUR/USD")
    try:
        executor._assert_execution_slot_available(
            test_db_session, "GBP/USD", account_id=pro_account.id
        )
    except ValueError:
        pass
    else:
        raise AssertionError("SMC_PRO slot cap was not enforced")


def test_smc_pro_result_is_independent(test_db_session):
    from app.services.indicators import IndicatorService
    from app.services.liquidity import LiquidityService

    now = datetime.now(timezone.utc)
    candles = []
    for i in range(120):
        ts = now - timedelta(hours=120 - i)
        price = 2000.0 + i * 0.3
        candles.append(
            type(
                "C",
                (),
                {
                    "timestamp": ts,
                    "open": price - 0.5,
                    "high": price + 2.0,
                    "low": price - 2.0,
                    "close": price,
                    "is_closed": True,
                },
            )()
        )

    indicators = IndicatorService().analyze_indicators(
        candles, symbol="XAU/USD", timeframe="1h"
    )
    structure = LiquidityService().analyze_liquidity_and_structure(
        candles, symbol="XAU/USD", timeframe="1h"
    )
    result = SMCProStrategy().analyze(
        symbol="XAU/USD",
        timeframe="1h",
        candles=candles,
        indicators=indicators,
        structure=structure,
        candles_dict={"1h": candles, "4h": candles},
    )
    assert result.strategy_name == "SMC_PRO"
    assert result.score in (0.0, 100.0)
    assert result.direction.value in ("WAIT", "BUY", "SELL")
    assert len(SignalGenerator().evaluate_market_signals_multi(
        candles_primary=candles,
        symbol="XAU/USD",
        timeframe="1h",
    )) >= 1
