"""Merge per-symbol multi-asset validation runs into one comparison report.

Running each symbol in its own process keeps the (CPU-bound) bar-by-bar replay
parallel, while this step produces the single side-by-side report required by
the Track 1 acceptance criteria.

Usage
-----
    cd server
    python scripts/merge_multiasset_reports.py \
        --parts reports/multiasset_xau.json reports/multiasset_eur.json \
                reports/multiasset_jpy.json \
        --json-out reports/smc_multiasset_track1.json \
        --md-out reports/smc_multiasset_track1_report.md
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVER_ROOT = REPO_ROOT / "server"
for _p in (str(SERVER_ROOT), str(SERVER_ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from multiasset_validation import format_report  # noqa: E402

# Ordering of the side-by-side table.
SYMBOL_ORDER = ["XAU/USD", "EUR/USD", "USD/JPY", "GBP/USD"]


def load_part(path: Path) -> Dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    runs = payload.get("runs") or []
    if len(runs) != 1:
        raise SystemExit(f"{path} must contain exactly one run, found {len(runs)}")
    return runs[0]


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Merge per-symbol Track 1 runs.")
    p.add_argument("--parts", nargs="+", type=Path, required=True)
    p.add_argument("--balance", type=float, default=2000.0)
    p.add_argument("--risk-percent", type=float, default=1.0)
    p.add_argument("--rr-multiple", type=float, default=3.0)
    p.add_argument("--allow-concurrency", action="store_true")
    p.add_argument("--json-out", type=Path, default=REPO_ROOT / "reports" / "smc_multiasset_track1.json")
    p.add_argument("--md-out", type=Path, default=REPO_ROOT / "reports" / "smc_multiasset_track1_report.md")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    bundles: List[Dict[str, Any]] = [load_part(p) for p in args.parts]
    bundles.sort(
        key=lambda b: SYMBOL_ORDER.index(b["symbol"])
        if b["symbol"] in SYMBOL_ORDER
        else len(SYMBOL_ORDER)
    )

    combined = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "account": {"balance": args.balance, "risk_percent": args.risk_percent},
        "runs": bundles,
    }
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(combined, indent=2), encoding="utf-8")
    report = format_report(bundles, args)
    args.md_out.write_text(report, encoding="utf-8")
    print(f"Merged {len(bundles)} run(s): {', '.join(b['symbol'] for b in bundles)}")
    print(f"Saved JSON: {args.json_out}")
    print(f"Saved MD  : {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
