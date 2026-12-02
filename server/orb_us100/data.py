"""Phase 1 Data Layer: Capital.com REST client & resumable MINUTE_5 cache for US100.

Verified against Capital.com Open API (https://open-api.capital.com/):
- Demo base URL: https://demo-api-capital.backend-capital.com
- Live base URL: https://api-capital.backend-capital.com
- Auth: POST /api/v1/session (1 req/s limit per API key) -> CST & X-SECURITY-TOKEN headers,
  valid for 10 minutes of inactivity.
- Market search: GET /api/v1/markets?searchTerm=US100
- Prices: GET /api/v1/prices/{epic}?resolution=MINUTE_5&from=...&to=...&max=1000
  (10 req/s general limit; max 1000 candles per request).
- Candles return separate bid and ask OHLC objects (openPrice, highPrice, lowPrice, closePrice).
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import pandas as pd
from dotenv import load_dotenv

DEMO_BASE_URL = "https://demo-api-capital.backend-capital.com"
LIVE_BASE_URL = "https://api-capital.backend-capital.com"

RAW_CACHE_COLUMNS: List[str] = [
    "timestamp",
    "open_bid",
    "high_bid",
    "low_bid",
    "close_bid",
    "open_ask",
    "high_ask",
    "low_ask",
    "close_ask",
    "volume",
]

MAX_CANDLES_PER_REQUEST = 1000
# 3 days of 5-minute bars = at most 3 * 288 = 864 bars (< 1000 cap).
CHUNK_DAYS_M5 = 3
CHUNK_DAYS_DAILY = 700
DEFAULT_SESSION_TTL_SECONDS = 540.0  # Refresh proactively before 10-minute idle expiry.
SESSION_MIN_INTERVAL_SECONDS = 1.05  # Strict <= 1 req/s on POST /session.
GENERAL_MIN_INTERVAL_SECONDS = 0.11  # Safely <= 10 req/s overall.


class CapitalDataError(Exception):
    """Raised when Capital.com data acquisition or authentication fails."""


@dataclass(frozen=True)
class CapitalConfig:
    env: str
    base_url: str
    api_key: str
    identifier: str
    password: str


def resolve_repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_cache_dir() -> Path:
    return resolve_repo_root() / "data" / "cache"


def load_capital_config(
    env: Optional[str] = None,
    env_file: Optional[Path] = None,
) -> CapitalConfig:
    """Load Capital.com credentials from env vars without exposing secrets.

    Priority:
      1. CAP_ENV (default 'demo'), CAP_API_KEY, CAP_IDENTIFIER, CAP_API_PASSWORD
      2. Existing repo env vars: CAPITAL_COM_API_KEY, CAPITAL_COM_EMAIL, CAPITAL_COM_PASSWORD
    """
    if env_file is not None and env_file.exists():
        load_dotenv(env_file, override=False)
    else:
        server_env = resolve_repo_root() / "server" / ".env"
        root_env = resolve_repo_root() / ".env"
        if server_env.exists():
            load_dotenv(server_env, override=False)
        if root_env.exists():
            load_dotenv(root_env, override=False)

    resolved_env = (env or os.getenv("CAP_ENV") or "demo").strip().lower()
    if resolved_env not in ("demo", "live"):
        raise CapitalDataError(f"Unsupported CAP_ENV='{resolved_env}'. Expected 'demo' or 'live'.")

    base_url = DEMO_BASE_URL if resolved_env == "demo" else LIVE_BASE_URL
    api_key = os.getenv("CAP_API_KEY") or os.getenv("CAPITAL_COM_API_KEY") or ""
    identifier = os.getenv("CAP_IDENTIFIER") or os.getenv("CAPITAL_COM_EMAIL") or ""
    password = os.getenv("CAP_API_PASSWORD") or os.getenv("CAPITAL_COM_PASSWORD") or ""

    if not api_key or not identifier or not password:
        raise CapitalDataError(
            "Missing Capital.com credentials. Set CAP_API_KEY/CAP_IDENTIFIER/CAP_API_PASSWORD "
            "(or CAPITAL_COM_API_KEY/CAPITAL_COM_EMAIL/CAPITAL_COM_PASSWORD)."
        )

    return CapitalConfig(
        env=resolved_env,
        base_url=base_url,
        api_key=api_key,
        identifier=identifier,
        password=password,
    )


class _RateLimiter:
    """Thread-safe minimum-interval rate limiter."""

    def __init__(self, min_interval_seconds: float) -> None:
        self.min_interval = max(0.0, float(min_interval_seconds))
        self._lock = threading.Lock()
        self._last_ts: float = 0.0

    def wait(self) -> None:
        if self.min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_ts
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last_ts = time.monotonic()


class CapitalComClient:
    """Rate-limited Capital.com REST client with token reuse & proactive refresh."""

    def __init__(
        self,
        config: CapitalConfig,
        http_client: Optional[httpx.Client] = None,
        timeout: float = 20.0,
        session_ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
        session_min_interval: float = SESSION_MIN_INTERVAL_SECONDS,
        general_min_interval: float = GENERAL_MIN_INTERVAL_SECONDS,
        max_retries: int = 4,
    ) -> None:
        self.config = config
        self.timeout = timeout
        self.session_ttl_seconds = session_ttl_seconds
        self.max_retries = max(1, max_retries)
        self._session_limiter = _RateLimiter(session_min_interval)
        self._general_limiter = _RateLimiter(general_min_interval)

        self.cst: Optional[str] = None
        self.security_token: Optional[str] = None
        self._last_activity_mono: Optional[float] = None

        self._owns_client = http_client is None
        self._client = http_client if http_client is not None else httpx.Client(timeout=timeout)

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def __enter__(self) -> "CapitalComClient":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @staticmethod
    def _header_ci(headers: Any, name: str) -> Optional[str]:
        target = name.lower()
        for k, v in headers.items():
            if str(k).lower() == target:
                return str(v) if v is not None else None
        return None

    def _session_valid(self) -> bool:
        if not self.cst or not self.security_token or self._last_activity_mono is None:
            return False
        return (time.monotonic() - self._last_activity_mono) < self.session_ttl_seconds

    def authenticate(self, force: bool = False) -> None:
        if not force and self._session_valid():
            return

        self._session_limiter.wait()
        self._general_limiter.wait()

        url = f"{self.config.base_url}/api/v1/session"
        headers = {
            "X-CAP-API-KEY": self.config.api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "identifier": self.config.identifier,
            "password": self.config.password,
            "encryptedPassword": False,
        }
        resp = self._client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise CapitalDataError(
                f"Capital.com session auth failed ({self.config.env}, HTTP {resp.status_code}): {resp.text}"
            )

        cst = self._header_ci(resp.headers, "CST")
        sec = self._header_ci(resp.headers, "X-SECURITY-TOKEN")
        if not cst or not sec:
            raise CapitalDataError("Session response missing CST or X-SECURITY-TOKEN headers.")

        self.cst = cst
        self.security_token = sec
        self._last_activity_mono = time.monotonic()

    def _request_json(self, path: str, params: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
        url = f"{self.config.base_url}{path}"
        reauthed = False
        for attempt in range(self.max_retries):
            if not self._session_valid():
                self.authenticate(force=True)
            self._general_limiter.wait()

            headers = {
                "X-CAP-API-KEY": self.config.api_key,
                "CST": self.cst or "",
                "X-SECURITY-TOKEN": self.security_token or "",
                "Content-Type": "application/json",
            }
            try:
                resp = self._client.get(url, headers=headers, params=params)
            except httpx.RequestError as exc:
                if attempt == self.max_retries - 1:
                    raise CapitalDataError(f"Request error for {path}: {exc}") from exc
                time.sleep(min(2 ** attempt, 5))
                continue

            if resp.status_code == 401 and not reauthed:
                reauthed = True
                self.authenticate(force=True)
                continue

            if resp.status_code == 429 and attempt < self.max_retries - 1:
                time.sleep(min(1.0 * (2 ** attempt), 8.0))
                continue

            if resp.status_code >= 500 and attempt < self.max_retries - 1:
                time.sleep(min(2 ** attempt, 5))
                continue

            self._last_activity_mono = time.monotonic()
            try:
                data = resp.json()
            except Exception:
                data = {}
            return resp.status_code, data

        raise CapitalDataError(f"Exhausted retries calling {path}")

    def search_epic(self, search_term: str = "US100") -> Dict[str, Any]:
        """Resolve instrument details via GET /api/v1/markets?searchTerm=..."""
        status, data = self._request_json("/api/v1/markets", params={"searchTerm": search_term})
        if status >= 400:
            raise CapitalDataError(f"Market search failed (HTTP {status}): {data}")
        markets = data.get("markets") or []
        for item in markets:
            if str(item.get("epic", "")).upper() == search_term.upper():
                return item
        if markets:
            return markets[0]
        raise CapitalDataError(f"No market found for searchTerm='{search_term}'")

    def fetch_prices(
        self,
        epic: str,
        resolution: str,
        from_utc: datetime,
        to_utc: datetime,
        max_candles: int = MAX_CANDLES_PER_REQUEST,
    ) -> List[Dict[str, Any]]:
        params = {
            "resolution": resolution,
            "from": from_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
            "to": to_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
            "max": min(max(1, int(max_candles)), MAX_CANDLES_PER_REQUEST),
        }
        status, data = self._request_json(f"/api/v1/prices/{epic}", params=params)
        if status == 404 and data.get("errorCode") == "error.prices.not-found":
            return []
        if status >= 400:
            raise CapitalDataError(
                f"Prices fetch failed for {epic} [{resolution}] {params['from']}..{params['to']} "
                f"(HTTP {status}): {data}"
            )
        return list(data.get("prices") or [])


def prices_to_dataframe(raw_prices: List[Dict[str, Any]]) -> pd.DataFrame:
    """Convert Capital.com prices JSON list into bid/ask OHLC DataFrame."""
    if not raw_prices:
        return pd.DataFrame(columns=RAW_CACHE_COLUMNS)

    rows: List[Dict[str, Any]] = []
    for item in raw_prices:
        ts_str = item.get("snapshotTimeUTC") or item.get("snapshotTime")
        op = item.get("openPrice") or {}
        hi = item.get("highPrice") or {}
        lo = item.get("lowPrice") or {}
        cl = item.get("closePrice") or {}
        rows.append(
            {
                "timestamp": ts_str,
                "open_bid": op.get("bid"),
                "high_bid": hi.get("bid"),
                "low_bid": lo.get("bid"),
                "close_bid": cl.get("bid"),
                "open_ask": op.get("ask"),
                "high_ask": hi.get("ask"),
                "low_ask": lo.get("ask"),
                "close_ask": cl.get("ask"),
                "volume": item.get("lastTradedVolume", 0.0),
            }
        )

    df = pd.DataFrame(rows, columns=RAW_CACHE_COLUMNS)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    for col in RAW_CACHE_COLUMNS[1:]:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    df = df.dropna(subset=["timestamp"]).drop_duplicates(subset=["timestamp"], keep="last")
    df = df.sort_values("timestamp", ascending=True).reset_index(drop=True)
    return df


def _merge_and_save_csv(cache_path: Path, frames: List[pd.DataFrame]) -> pd.DataFrame:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    non_empty = [f for f in frames if f is not None and not f.empty]
    if not non_empty:
        merged = pd.DataFrame(columns=RAW_CACHE_COLUMNS)
    else:
        merged = pd.concat(non_empty, ignore_index=True)
        merged["timestamp"] = pd.to_datetime(merged["timestamp"], utc=True)
        merged = (
            merged.drop_duplicates(subset=["timestamp"], keep="last")
            .sort_values("timestamp", ascending=True)
            .reset_index(drop=True)
        )

    tmp_path = cache_path.with_suffix(cache_path.suffix + ".tmp")
    out = merged.copy()
    if not out.empty:
        out["timestamp"] = out["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    out.to_csv(tmp_path, index=False)
    tmp_path.replace(cache_path)
    return merged


def load_cached_csv(cache_path: Path) -> pd.DataFrame:
    if not cache_path.exists():
        return pd.DataFrame(columns=RAW_CACHE_COLUMNS)
    df = pd.read_csv(cache_path)
    if df.empty:
        return pd.DataFrame(columns=RAW_CACHE_COLUMNS)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    for col in RAW_CACHE_COLUMNS[1:]:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    return (
        df.dropna(subset=["timestamp"])
        .drop_duplicates(subset=["timestamp"], keep="last")
        .sort_values("timestamp", ascending=True)
        .reset_index(drop=True)
    )


def _load_state(state_path: Path) -> Dict[str, Any]:
    if not state_path.exists():
        return {}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(state_path: Path, state: Dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(state_path)


def download_history_resumable(
    client: CapitalComClient,
    epic: str = "US100",
    resolution: str = "MINUTE_5",
    cache_path: Optional[Path] = None,
    end_utc: Optional[datetime] = None,
    earliest_probe_utc: Optional[datetime] = None,
    chunk_days: Optional[int] = None,
    save_every_chunks: int = 15,
    max_consecutive_empty_chunks: int = 6,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Resumably download historical candles into a local CSV cache under data/cache/.

    Walks backwards from ``end_utc`` in ``chunk_days`` windows until either
    ``earliest_probe_utc`` is reached or ``max_consecutive_empty_chunks``
    consecutive windows return no data (provider history floor). Also tops up
    any newer bars between the cached maximum timestamp and ``end_utc``.
    """
    cache_dir = default_cache_dir()
    if cache_path is None:
        suffix = "minute_5" if resolution == "MINUTE_5" else resolution.lower()
        cache_path = cache_dir / f"{epic.lower()}_{suffix}.csv"
    state_path = cache_path.with_name(cache_path.stem + "_state.json")

    if chunk_days is None:
        chunk_days = CHUNK_DAYS_M5 if resolution == "MINUTE_5" else CHUNK_DAYS_DAILY

    now_utc = (end_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(second=0, microsecond=0)
    floor_utc = (
        earliest_probe_utc.astimezone(timezone.utc)
        if earliest_probe_utc is not None
        else datetime(2020, 1, 1, tzinfo=timezone.utc)
    )

    existing_df = load_cached_csv(cache_path)
    state = _load_state(state_path)

    pending_frames: List[pd.DataFrame] = [existing_df] if not existing_df.empty else []
    requests_made = 0

    def _flush(cur_state: Dict[str, Any]) -> pd.DataFrame:
        nonlocal pending_frames
        merged_df = _merge_and_save_csv(cache_path, pending_frames)
        pending_frames = [merged_df] if not merged_df.empty else []
        _save_state(state_path, cur_state)
        return merged_df

    # 1. Top up forward from cached latest timestamp -> now_utc
    if not existing_df.empty:
        cached_max = existing_df["timestamp"].max().to_pydatetime()
        fwd_cursor = cached_max - timedelta(minutes=5)
        while fwd_cursor < now_utc:
            fwd_end = min(fwd_cursor + timedelta(days=chunk_days), now_utc)
            prices = client.fetch_prices(epic, resolution, fwd_cursor, fwd_end)
            requests_made += 1
            if prices:
                pending_frames.append(prices_to_dataframe(prices))
            fwd_cursor = fwd_end

    # 2. Backfill backwards from earliest_checked_utc -> floor_utc
    backfill_complete = bool(state.get("backfill_complete", False))
    if not backfill_complete:
        if state.get("earliest_checked_utc"):
            cursor_end = datetime.fromisoformat(state["earliest_checked_utc"])
        elif not existing_df.empty:
            cursor_end = existing_df["timestamp"].min().to_pydatetime()
        else:
            cursor_end = now_utc

        consecutive_empty = int(state.get("consecutive_empty", 0))
        chunks_since_flush = 0

        while cursor_end > floor_utc and consecutive_empty < max_consecutive_empty_chunks:
            cursor_start = max(cursor_end - timedelta(days=chunk_days), floor_utc)
            prices = client.fetch_prices(epic, resolution, cursor_start, cursor_end)
            requests_made += 1

            if prices:
                pending_frames.append(prices_to_dataframe(prices))
                consecutive_empty = 0
            else:
                consecutive_empty += 1

            cursor_end = cursor_start
            chunks_since_flush += 1

            state.update(
                {
                    "epic": epic,
                    "resolution": resolution,
                    "earliest_checked_utc": cursor_end.isoformat(),
                    "consecutive_empty": consecutive_empty,
                    "backfill_complete": False,
                    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                }
            )
            if chunks_since_flush >= save_every_chunks:
                existing_df = _flush(state)
                chunks_since_flush = 0

        state["backfill_complete"] = True
        state["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        existing_df = _flush(state)
    else:
        existing_df = _flush(state)

    summary = build_cache_summary(existing_df, epic=epic, resolution=resolution, requests_made=requests_made)
    return existing_df, summary


def build_cache_summary(
    df: pd.DataFrame,
    epic: str = "US100",
    resolution: str = "MINUTE_5",
    requests_made: int = 0,
) -> Dict[str, Any]:
    if df.empty:
        return {
            "epic": epic,
            "resolution": resolution,
            "rows": 0,
            "start_utc": None,
            "end_utc": None,
            "years": 0.0,
            "has_bid_ask": False,
            "crossed_spread_rows": 0,
            "requests_made": requests_made,
        }
    start_ts = df["timestamp"].min()
    end_ts = df["timestamp"].max()
    years = (end_ts - start_ts).total_seconds() / (365.25 * 86400.0)
    has_bid_ask = bool(df["close_bid"].notna().all() and df["close_ask"].notna().all())
    crossed = int((df["close_ask"] < df["close_bid"]).sum()) if has_bid_ask else 0
    return {
        "epic": epic,
        "resolution": resolution,
        "rows": int(len(df)),
        "start_utc": start_ts.isoformat(),
        "end_utc": end_ts.isoformat(),
        "years": round(years, 3),
        "has_bid_ask": has_bid_ask,
        "crossed_spread_rows": crossed,
        "requests_made": requests_made,
    }


def _main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Download Capital.com US100 history to data/cache/")
    parser.add_argument("--env", choices=["demo", "live"], default=None)
    parser.add_argument("--epic", default="US100")
    parser.add_argument("--resolution", default="MINUTE_5")
    args = parser.parse_args()

    cfg = load_capital_config(env=args.env)
    with CapitalComClient(cfg) as client:
        client.authenticate()
        mkt = client.search_epic(args.epic)
        epic = mkt.get("epic", args.epic)
        print(f"Resolved market: epic={epic}, name={mkt.get('instrumentName')}, type={mkt.get('instrumentType')}")
        _, summary = download_history_resumable(client, epic=epic, resolution=args.resolution)
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    _main()
