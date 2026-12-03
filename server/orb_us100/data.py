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
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import pandas as pd

from app.core.capital_config import (
    DEMO_BASE_URL,
    LIVE_BASE_URL,
    CapitalConfigError,
    resolve_capital_settings_from_env,
)

logger = logging.getLogger("orb_us100.data")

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


RESOLUTION_DELTAS: Dict[str, timedelta] = {
    "MINUTE": timedelta(minutes=1),
    "MINUTE_5": timedelta(minutes=5),
    "MINUTE_15": timedelta(minutes=15),
    "MINUTE_30": timedelta(minutes=30),
    "HOUR": timedelta(hours=1),
    "HOUR_4": timedelta(hours=4),
    "DAY": timedelta(days=1),
    "WEEK": timedelta(weeks=1),
}


def ensure_utc_datetime(dt: datetime) -> datetime:
    """Normalize a datetime to UTC; naive datetimes are treated explicitly as UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolution_timedelta(resolution: str) -> timedelta:
    key = (resolution or "").strip().upper()
    if key not in RESOLUTION_DELTAS:
        raise CapitalDataError(f"Unsupported Capital.com resolution '{resolution}'.")
    return RESOLUTION_DELTAS[key]


def load_capital_config(
    env: Optional[str] = None,
    env_file: Optional[Path] = None,
) -> CapitalConfig:
    """Load Capital.com credentials via the single authoritative config resolver.

    Fails safely on missing credentials, ambiguous environments, or conflicts
    between canonical ``CAPITAL_COM_*`` and legacy ``CAP_*`` variables.
    Never prints or exposes secrets.
    """
    try:
        resolved = resolve_capital_settings_from_env(
            requested_env=env,
            env_file=env_file,
        )
    except CapitalConfigError as exc:
        raise CapitalDataError(str(exc)) from exc

    return CapitalConfig(
        env=resolved.env,
        base_url=resolved.base_url,
        api_key=resolved.api_key,
        identifier=resolved.identifier,
        password=resolved.password,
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
        logger.info(
            "Capital.com REST session authenticated (env=%s, base_url=%s).",
            self.config.env,
            self.config.base_url,
        )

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
        from_norm = ensure_utc_datetime(from_utc)
        to_norm = ensure_utc_datetime(to_utc)
        params = {
            "resolution": resolution,
            "from": from_norm.strftime("%Y-%m-%dT%H:%M:%S"),
            "to": to_norm.strftime("%Y-%m-%dT%H:%M:%S"),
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


def filter_completed_candles(
    df: pd.DataFrame,
    resolution: str = "MINUTE_5",
    now_utc: Optional[datetime] = None,
) -> Tuple[pd.DataFrame, int]:
    """Exclude incomplete/forming candles where ``timestamp + candle_duration > now_utc``."""
    if df is None or df.empty:
        return pd.DataFrame(columns=RAW_CACHE_COLUMNS), 0

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], utc=True, errors="coerce")
    work = work.dropna(subset=["timestamp"])
    if work.empty:
        return pd.DataFrame(columns=RAW_CACHE_COLUMNS), 0

    ref_now = ensure_utc_datetime(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    candle_delta = pd.Timedelta(resolution_timedelta(resolution))
    completed_mask = (work["timestamp"] + candle_delta) <= pd.Timestamp(ref_now)
    excluded_count = int((~completed_mask).sum())
    filtered = work[completed_mask].reset_index(drop=True)
    return filtered, excluded_count


def prices_to_dataframe(
    raw_prices: List[Dict[str, Any]],
    *,
    resolution: str = "MINUTE_5",
    now_utc: Optional[datetime] = None,
) -> pd.DataFrame:
    """Convert Capital.com prices JSON list into a sorted UTC bid/ask OHLC DataFrame."""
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
    if now_utc is not None:
        df, _ = filter_completed_candles(df, resolution=resolution, now_utc=now_utc)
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


def inspect_cache_provenance(
    cache_path: Path,
    expected_env: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect a cache CSV and its state JSON for Capital.com environment provenance."""
    state_path = cache_path.with_name(cache_path.stem + "_state.json")
    existing_df = load_cached_csv(cache_path)
    state = _load_state(state_path)
    recorded_env = str(state.get("capital_env") or "").strip().lower() or None

    if existing_df.empty:
        return {
            "status": "EMPTY",
            "verified": True,
            "capital_env": recorded_env,
            "rows": 0,
            "cache_path": str(cache_path),
            "state_path": str(state_path),
        }

    if not recorded_env:
        return {
            "status": "UNVERIFIED_PROVENANCE",
            "verified": False,
            "capital_env": None,
            "rows": int(len(existing_df)),
            "cache_path": str(cache_path),
            "state_path": str(state_path),
        }

    if expected_env and recorded_env != expected_env.strip().lower():
        return {
            "status": "ENV_MISMATCH",
            "verified": False,
            "capital_env": recorded_env,
            "expected_env": expected_env.strip().lower(),
            "rows": int(len(existing_df)),
            "cache_path": str(cache_path),
            "state_path": str(state_path),
        }

    return {
        "status": "VERIFIED",
        "verified": True,
        "capital_env": recorded_env,
        "rows": int(len(existing_df)),
        "cache_path": str(cache_path),
        "state_path": str(state_path),
    }


def tag_legacy_cache_provenance(
    cache_path: Path,
    capital_env: str,
    *,
    epic: str = "US100",
    resolution: str = "MINUTE_5",
) -> Dict[str, Any]:
    """Explicitly tag an unverified legacy cache state file with its Capital.com environment.

    Idempotent when already tagged with ``capital_env``. Refuses to overwrite a
    conflicting environment tag or tag a non-existent/empty cache.
    """
    normalized_env = (capital_env or "").strip().lower()
    if normalized_env not in ("demo", "live"):
        raise CapitalDataError(f"Unsupported capital_env='{capital_env}'. Expected 'demo' or 'live'.")

    prov = inspect_cache_provenance(cache_path, expected_env=normalized_env)
    if prov["status"] == "EMPTY":
        raise CapitalDataError(f"Cannot tag empty or missing cache at '{cache_path}'.")
    if prov["status"] == "ENV_MISMATCH":
        raise CapitalDataError(
            f"Refusing to re-tag cache '{cache_path}': already tagged as "
            f"capital_env='{prov['capital_env']}', cannot overwrite with '{normalized_env}'."
        )

    state_path = Path(prov["state_path"])
    state = _load_state(state_path)
    if prov["status"] == "VERIFIED":
        return {
            "action": "already_verified",
            "capital_env": normalized_env,
            "rows": prov["rows"],
            "state_path": str(state_path),
        }

    base_url = DEMO_BASE_URL if normalized_env == "demo" else LIVE_BASE_URL
    state.update(
        {
            "epic": state.get("epic") or epic,
            "resolution": state.get("resolution") or resolution,
            "capital_env": normalized_env,
            "base_url": base_url,
            "provenance_verified_at_utc": datetime.now(timezone.utc).isoformat(),
            "provenance_note": "Explicit one-time legacy cache provenance verification",
        }
    )
    _save_state(state_path, state)
    return {
        "action": "tagged",
        "capital_env": normalized_env,
        "base_url": base_url,
        "rows": prov["rows"],
        "state_path": str(state_path),
    }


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
    allow_unverified_legacy_cache: bool = False,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Resumably download completed historical candles into a local CSV cache.

    Walks backwards from ``end_utc`` in ``chunk_days`` windows until either
    ``earliest_probe_utc`` is reached or ``max_consecutive_empty_chunks``
    consecutive windows return no data (provider history floor). Also tops up
    newer completed bars between the cached maximum timestamp and ``end_utc``.
    Refuses to mix ``demo`` and ``live`` data or append to unverified caches.
    """
    cache_dir = default_cache_dir()
    if cache_path is None:
        suffix = "minute_5" if resolution == "MINUTE_5" else resolution.lower()
        cache_path = cache_dir / f"{epic.lower()}_{suffix}.csv"
    state_path = cache_path.with_name(cache_path.stem + "_state.json")

    if chunk_days is None:
        chunk_days = CHUNK_DAYS_M5 if resolution == "MINUTE_5" else CHUNK_DAYS_DAILY

    candle_delta = resolution_timedelta(resolution)
    ref_now_utc = ensure_utc_datetime(end_utc) if end_utc is not None else datetime.now(timezone.utc)
    floor_utc = (
        ensure_utc_datetime(earliest_probe_utc)
        if earliest_probe_utc is not None
        else datetime(2020, 1, 1, tzinfo=timezone.utc)
    )

    provenance = inspect_cache_provenance(cache_path, expected_env=client.config.env)
    if provenance["status"] == "ENV_MISMATCH":
        raise CapitalDataError(
            f"Refusing to mix Capital.com '{client.config.env}' candles into cache '{cache_path}' "
            f"which has provenance capital_env='{provenance['capital_env']}'."
        )
    if provenance["status"] == "UNVERIFIED_PROVENANCE":
        if not allow_unverified_legacy_cache:
            raise CapitalDataError(
                f"Existing cache '{cache_path}' ({provenance['rows']} rows) lacks environment "
                f"provenance (demo vs live). Verify its source before mixing with "
                f"'{client.config.env}' data."
            )
        logger.warning(
            "Cache '%s' lacks environment provenance; proceeding only because "
            "allow_unverified_legacy_cache=True (env=%s).",
            cache_path,
            client.config.env,
        )

    existing_df = load_cached_csv(cache_path)
    state = _load_state(state_path)
    state["capital_env"] = client.config.env
    state["base_url"] = client.config.base_url
    state["epic"] = epic
    state["resolution"] = resolution

    pending_frames: List[pd.DataFrame] = [existing_df] if not existing_df.empty else []
    has_unflushed_data = False
    requests_made = 0
    excluded_incomplete = 0

    def _flush(cur_state: Dict[str, Any]) -> pd.DataFrame:
        nonlocal pending_frames, has_unflushed_data
        cur_state["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        merged_df = _merge_and_save_csv(cache_path, pending_frames)
        pending_frames = [merged_df] if not merged_df.empty else []
        _save_state(state_path, cur_state)
        has_unflushed_data = False
        return merged_df

    # 1. Top up forward from cached latest timestamp -> ref_now_utc (completed bars only)
    if not existing_df.empty:
        cached_max = ensure_utc_datetime(existing_df["timestamp"].max().to_pydatetime())
        fwd_cursor = cached_max - candle_delta
        fwd_chunks_since_flush = 0
        try:
            while fwd_cursor < ref_now_utc:
                fwd_end = min(fwd_cursor + timedelta(days=chunk_days), ref_now_utc)
                prices = client.fetch_prices(epic, resolution, fwd_cursor, fwd_end)
                requests_made += 1
                if prices:
                    chunk_df = prices_to_dataframe(prices)
                    completed_df, skipped = filter_completed_candles(
                        chunk_df, resolution=resolution, now_utc=ref_now_utc
                    )
                    excluded_incomplete += skipped
                    if not completed_df.empty:
                        pending_frames.append(completed_df)
                        has_unflushed_data = True
                fwd_cursor = fwd_end
                fwd_chunks_since_flush += 1
                if fwd_chunks_since_flush >= save_every_chunks and has_unflushed_data:
                    existing_df = _flush(state)
                    fwd_chunks_since_flush = 0
        finally:
            if has_unflushed_data:
                existing_df = _flush(state)

    # 2. Backfill backwards from earliest_checked_utc -> floor_utc
    backfill_complete = bool(state.get("backfill_complete", False))
    if not backfill_complete:
        if state.get("earliest_checked_utc"):
            cursor_end = ensure_utc_datetime(datetime.fromisoformat(state["earliest_checked_utc"]))
        elif not existing_df.empty:
            cursor_end = ensure_utc_datetime(existing_df["timestamp"].min().to_pydatetime())
        else:
            cursor_end = ref_now_utc

        consecutive_empty = int(state.get("consecutive_empty", 0))
        chunks_since_flush = 0

        try:
            while cursor_end > floor_utc and consecutive_empty < max_consecutive_empty_chunks:
                cursor_start = max(cursor_end - timedelta(days=chunk_days), floor_utc)
                prices = client.fetch_prices(epic, resolution, cursor_start, cursor_end)
                requests_made += 1

                if prices:
                    chunk_df = prices_to_dataframe(prices)
                    completed_df, skipped = filter_completed_candles(
                        chunk_df, resolution=resolution, now_utc=ref_now_utc
                    )
                    excluded_incomplete += skipped
                    if not completed_df.empty:
                        pending_frames.append(completed_df)
                        has_unflushed_data = True
                        consecutive_empty = 0
                    else:
                        consecutive_empty += 1
                else:
                    consecutive_empty += 1

                cursor_end = cursor_start
                chunks_since_flush += 1

                state.update(
                    {
                        "epic": epic,
                        "resolution": resolution,
                        "capital_env": client.config.env,
                        "base_url": client.config.base_url,
                        "earliest_checked_utc": cursor_end.isoformat(),
                        "consecutive_empty": consecutive_empty,
                        "backfill_complete": False,
                    }
                )
                if chunks_since_flush >= save_every_chunks:
                    existing_df = _flush(state)
                    chunks_since_flush = 0
        except Exception:
            if has_unflushed_data or chunks_since_flush > 0:
                existing_df = _flush(state)
            raise

        state["backfill_complete"] = True
        existing_df = _flush(state)
    else:
        existing_df = _flush(state)

    summary = build_cache_summary(
        existing_df,
        epic=epic,
        resolution=resolution,
        requests_made=requests_made,
        capital_env=client.config.env,
        excluded_incomplete_candles=excluded_incomplete,
    )
    return existing_df, summary


def build_cache_summary(
    df: pd.DataFrame,
    epic: str = "US100",
    resolution: str = "MINUTE_5",
    requests_made: int = 0,
    capital_env: Optional[str] = None,
    excluded_incomplete_candles: int = 0,
) -> Dict[str, Any]:
    if df.empty:
        return {
            "epic": epic,
            "resolution": resolution,
            "capital_env": capital_env,
            "rows": 0,
            "start_utc": None,
            "end_utc": None,
            "years": 0.0,
            "has_bid_ask": False,
            "crossed_spread_rows": 0,
            "requests_made": requests_made,
            "excluded_incomplete_candles": excluded_incomplete_candles,
        }
    start_ts = df["timestamp"].min()
    end_ts = df["timestamp"].max()
    years = (end_ts - start_ts).total_seconds() / (365.25 * 86400.0)
    has_bid_ask = bool(
        all(
            col in df.columns and df[col].notna().all()
            for col in (
                "open_bid",
                "high_bid",
                "low_bid",
                "close_bid",
                "open_ask",
                "high_ask",
                "low_ask",
                "close_ask",
            )
        )
    )
    if has_bid_ask:
        crossed = int(
            (
                (df["open_ask"] < df["open_bid"])
                | (df["high_ask"] < df["high_bid"])
                | (df["low_ask"] < df["low_bid"])
                | (df["close_ask"] < df["close_bid"])
            ).sum()
        )
    else:
        crossed = 0
    return {
        "epic": epic,
        "resolution": resolution,
        "capital_env": capital_env,
        "rows": int(len(df)),
        "start_utc": start_ts.isoformat(),
        "end_utc": end_ts.isoformat(),
        "years": round(years, 3),
        "has_bid_ask": has_bid_ask,
        "crossed_spread_rows": crossed,
        "requests_made": requests_made,
        "excluded_incomplete_candles": excluded_incomplete_candles,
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
