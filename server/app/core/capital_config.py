"""Authoritative Capital.com environment and credential resolution.

Provides a single deterministic configuration path shared across the Capital.com
provider and the US100 ORB data pipeline, preventing silent demo/live mixing
or ambiguous environment fallbacks. Never logs or exposes secrets.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Tuple

from dotenv import load_dotenv

DEMO_BASE_URL = "https://demo-api-capital.backend-capital.com"
LIVE_BASE_URL = "https://api-capital.backend-capital.com"

CAPITAL_ENV_BASE_URLS: dict[str, str] = {
    "demo": DEMO_BASE_URL,
    "live": LIVE_BASE_URL,
}


class CapitalConfigError(ValueError):
    """Raised when Capital.com environment or credentials are missing or ambiguous."""


@dataclass(frozen=True)
class ResolvedCapitalSettings:
    """Validated Capital.com environment and credential configuration."""

    env: str  # "demo" | "live"
    base_url: str
    api_key: str
    identifier: str
    password: str
    source_env_var: str


def _clean(value: Optional[str]) -> str:
    return (value or "").strip()


def infer_capital_env_from_url(base_url: Optional[str]) -> Optional[str]:
    """Map an explicit Capital.com REST base URL to 'demo' or 'live'."""
    cleaned = _clean(base_url).rstrip("/").lower()
    if not cleaned:
        return None
    if cleaned == DEMO_BASE_URL:
        return "demo"
    if cleaned == LIVE_BASE_URL:
        return "live"
    raise CapitalConfigError(
        f"Unrecognized CAPITAL_COM_BASE_URL '{cleaned}'. "
        f"Expected '{DEMO_BASE_URL}' (demo) or '{LIVE_BASE_URL}' (live)."
    )


def _normalize_env_name(raw_env: Optional[str], var_name: str) -> Optional[str]:
    cleaned = _clean(raw_env).lower()
    if not cleaned:
        return None
    if cleaned not in CAPITAL_ENV_BASE_URLS:
        raise CapitalConfigError(
            f"Unsupported {var_name}='{cleaned}'. Expected 'demo' or 'live'."
        )
    return cleaned


def load_dotenv_files(env_file: Optional[Path] = None, repo_root: Optional[Path] = None) -> None:
    """Load .env files without overriding already-set process env vars."""
    if env_file is not None:
        if env_file.exists():
            load_dotenv(env_file, override=False)
        return

    root = repo_root or Path(__file__).resolve().parents[3]
    server_env = root / "server" / ".env"
    root_env = root / ".env"
    if server_env.exists():
        load_dotenv(server_env, override=False)
    if root_env.exists():
        load_dotenv(root_env, override=False)


def resolve_capital_env(
    *,
    requested_env: Optional[str] = None,
    capital_com_env: Optional[str] = None,
    cap_env: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Resolve and cross-validate Capital.com environment ('demo' or 'live').

    Returns ``(resolved_env, base_url, source_description)``.
    Raises ``CapitalConfigError`` on conflicts or when no environment is specified.
    """
    req_norm = _normalize_env_name(requested_env, "env")
    canon_norm = _normalize_env_name(capital_com_env, "CAPITAL_COM_ENV")
    legacy_norm = _normalize_env_name(cap_env, "CAP_ENV")
    url_norm = infer_capital_env_from_url(base_url)

    if canon_norm and legacy_norm and canon_norm != legacy_norm:
        raise CapitalConfigError(
            f"Conflicting Capital.com environment variables: "
            f"CAPITAL_COM_ENV='{canon_norm}' vs CAP_ENV='{legacy_norm}'."
        )

    configured_env = canon_norm or legacy_norm
    configured_source = "CAPITAL_COM_ENV" if canon_norm else ("CAP_ENV" if legacy_norm else "")

    if configured_env and url_norm and configured_env != url_norm:
        raise CapitalConfigError(
            f"Conflicting Capital.com environment configuration: "
            f"{configured_source}='{configured_env}' conflicts with "
            f"CAPITAL_COM_BASE_URL ('{url_norm}')."
        )

    env_from_settings = configured_env or url_norm
    env_from_settings_source = configured_source or ("CAPITAL_COM_BASE_URL" if url_norm else "")

    if req_norm and env_from_settings and req_norm != env_from_settings:
        raise CapitalConfigError(
            f"Requested Capital.com environment '{req_norm}' conflicts with "
            f"configured {env_from_settings_source}='{env_from_settings}'."
        )

    resolved = req_norm or env_from_settings
    if not resolved:
        raise CapitalConfigError(
            "Ambiguous Capital.com environment: neither CAPITAL_COM_ENV, CAP_ENV, "
            "nor CAPITAL_COM_BASE_URL is configured. Explicitly set "
            "CAPITAL_COM_ENV='demo' or 'live' (never silently falling back)."
        )

    source = (
        "explicit_arg"
        if req_norm and not env_from_settings
        else (f"explicit_arg+{env_from_settings_source}" if req_norm else env_from_settings_source)
    )
    return resolved, CAPITAL_ENV_BASE_URLS[resolved], source


def resolve_capital_credentials(
    *,
    capital_api_key: Optional[str] = None,
    cap_api_key: Optional[str] = None,
    capital_email: Optional[str] = None,
    cap_identifier: Optional[str] = None,
    capital_password: Optional[str] = None,
    cap_password: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Resolve Capital.com credentials, failing on conflicting canonical vs legacy vars."""
    pairs = [
        ("CAPITAL_COM_API_KEY", _clean(capital_api_key), "CAP_API_KEY", _clean(cap_api_key)),
        ("CAPITAL_COM_EMAIL", _clean(capital_email), "CAP_IDENTIFIER", _clean(cap_identifier)),
        ("CAPITAL_COM_PASSWORD", _clean(capital_password), "CAP_API_PASSWORD", _clean(cap_password)),
    ]
    resolved: list[str] = []
    for canon_name, canon_val, legacy_name, legacy_val in pairs:
        if canon_val and legacy_val and canon_val != legacy_val:
            raise CapitalConfigError(
                f"Conflicting Capital.com credential variables: {canon_name} and {legacy_name} "
                f"both set with different values."
            )
        resolved.append(canon_val or legacy_val)

    api_key, identifier, password = resolved
    if not api_key or not identifier or not password:
        raise CapitalConfigError(
            "Missing Capital.com credentials. Set CAPITAL_COM_API_KEY, "
            "CAPITAL_COM_EMAIL, and CAPITAL_COM_PASSWORD (or legacy CAP_* aliases)."
        )
    return api_key, identifier, password


def resolve_capital_settings_from_env(
    *,
    requested_env: Optional[str] = None,
    environ: Optional[Mapping[str, str]] = None,
    env_file: Optional[Path] = None,
    load_env: bool = True,
) -> ResolvedCapitalSettings:
    """Load and validate Capital.com environment and credentials from env."""
    if load_env and environ is None:
        load_dotenv_files(env_file=env_file)

    env_map = environ if environ is not None else os.environ

    resolved_env, base_url, source_var = resolve_capital_env(
        requested_env=requested_env,
        capital_com_env=env_map.get("CAPITAL_COM_ENV"),
        cap_env=env_map.get("CAP_ENV"),
        base_url=env_map.get("CAPITAL_COM_BASE_URL"),
    )
    api_key, identifier, password = resolve_capital_credentials(
        capital_api_key=env_map.get("CAPITAL_COM_API_KEY"),
        cap_api_key=env_map.get("CAP_API_KEY"),
        capital_email=env_map.get("CAPITAL_COM_EMAIL"),
        cap_identifier=env_map.get("CAP_IDENTIFIER"),
        capital_password=env_map.get("CAPITAL_COM_PASSWORD"),
        cap_password=env_map.get("CAP_API_PASSWORD"),
    )
    return ResolvedCapitalSettings(
        env=resolved_env,
        base_url=base_url,
        api_key=api_key,
        identifier=identifier,
        password=password,
        source_env_var=source_var,
    )


def validate_capital_startup_config(
    *,
    capital_com_env: Optional[str] = None,
    cap_env: Optional[str] = None,
    base_url: Optional[str] = None,
    capital_api_key: Optional[str] = None,
    cap_api_key: Optional[str] = None,
    capital_email: Optional[str] = None,
    cap_identifier: Optional[str] = None,
    capital_password: Optional[str] = None,
    cap_password: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Validate Capital.com startup configuration without requiring credentials in SMC-only mode.

    - Always raises ``CapitalConfigError`` on conflicting env vars, unrecognized base URL,
      or conflicting canonical vs legacy credential pairs.
    - Returns ``(resolved_env, warning_message)``. If credentials are present without an
      explicit environment, returns ``(None, warning_message)`` so SMC-only startup is not
      blocked while Capital.com data acquisition remains safely gated.
    """
    has_any_creds = any(
        _clean(v)
        for v in (
            capital_api_key,
            cap_api_key,
            capital_email,
            cap_identifier,
            capital_password,
            cap_password,
        )
    )
    has_any_env_or_url = any(_clean(v) for v in (capital_com_env, cap_env, base_url))

    if has_any_creds:
        # Validate credential pair consistency even if one field is missing only partially
        for canon_name, canon_val, legacy_name, legacy_val in (
            ("CAPITAL_COM_API_KEY", _clean(capital_api_key), "CAP_API_KEY", _clean(cap_api_key)),
            ("CAPITAL_COM_EMAIL", _clean(capital_email), "CAP_IDENTIFIER", _clean(cap_identifier)),
            ("CAPITAL_COM_PASSWORD", _clean(capital_password), "CAP_API_PASSWORD", _clean(cap_password)),
        ):
            if canon_val and legacy_val and canon_val != legacy_val:
                raise CapitalConfigError(
                    f"Conflicting Capital.com credential variables: {canon_name} and {legacy_name}."
                )

    if has_any_env_or_url:
        resolved_env, _, _ = resolve_capital_env(
            capital_com_env=capital_com_env,
            cap_env=cap_env,
            base_url=base_url,
        )
        return resolved_env, None

    if has_any_creds:
        return (
            None,
            "Capital.com credentials are present without CAPITAL_COM_ENV or CAPITAL_COM_BASE_URL; "
            "Capital.com data downloads will fail safely until environment ('demo' or 'live') is explicitly set.",
        )

    return None, None
