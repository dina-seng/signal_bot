"""One-time migration script to tag legacy US100 ORB cache provenance.

Inspects ``data/cache/us100_minute_5_state.json`` and tags ``capital_env="live"``
(without modifying historical CSV candles) so resumable downloads and shadow
tracking can verify environment provenance before appending new bars.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from orb_us100.data import (  # noqa: E402
    default_cache_dir,
    inspect_cache_provenance,
    tag_legacy_cache_provenance,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Tag legacy Capital.com ORB cache provenance in *_state.json."
    )
    parser.add_argument(
        "--env",
        choices=["demo", "live"],
        default="live",
        help="Verified Capital.com environment that produced the legacy cache (default: live).",
    )
    parser.add_argument("--epic", default="US100")
    parser.add_argument("--resolution", default="MINUTE_5")
    parser.add_argument("--cache-path", type=Path, default=None)
    args = parser.parse_args()

    cache_path = args.cache_path or (
        default_cache_dir() / f"{args.epic.lower()}_{'minute_5' if args.resolution == 'MINUTE_5' else args.resolution.lower()}.csv"
    )
    before = inspect_cache_provenance(cache_path, expected_env=args.env)
    print("Before:", json.dumps(before, indent=2))

    result = tag_legacy_cache_provenance(
        cache_path=cache_path,
        capital_env=args.env,
        epic=args.epic,
        resolution=args.resolution,
    )
    print("Migration result:", json.dumps(result, indent=2))

    after = inspect_cache_provenance(cache_path, expected_env=args.env)
    print("After:", json.dumps(after, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
