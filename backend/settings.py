"""Application configuration, .env loading, and secret redaction."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_CACHE_DIR = PROJECT_ROOT / "data_cache"

DELTA_INDIA_BASE_URL = "https://api.india.delta.exchange"
DELTA_INDIA_WS_URL = "wss://public-socket.india.delta.exchange"
DELTA_TESTNET_BASE_URL = "https://cdn-ind.testnet.deltaex.org"

DEFAULT_INR_PER_USD = 85.0


@dataclass(frozen=True)
class KeyPairStatus:
    """Configuration status of a key/secret credential pair without exposing values."""

    configured: bool
    partial: bool
    error: str | None = None


@dataclass(frozen=True)
class Settings:
    """Validated runtime settings for Algo X-Ray.

    Secrets are stored with repr=False and helper methods redact any secret substrings.
    """

    delta_india_api_key: str = field(default="", repr=False)
    delta_india_api_secret: str = field(default="", repr=False)
    delta_testnet_api_key: str = field(default="", repr=False)
    delta_testnet_api_secret: str = field(default="", repr=False)
    xray_inr_per_usd: float = DEFAULT_INR_PER_USD
    xray_host: str = "127.0.0.1"
    xray_port: int = 8000
    xray_public_origin: str = ""
    xray_session_secret: str = field(default_factory=lambda: secrets.token_hex(32), repr=False)
    env_file_present: bool = False
    cache_dir: Path = DATA_CACHE_DIR

    @property
    def india_key_status(self) -> KeyPairStatus:
        has_key = bool(self.delta_india_api_key)
        has_sec = bool(self.delta_india_api_secret)
        if has_key and has_sec:
            return KeyPairStatus(configured=True, partial=False)
        if has_key or has_sec:
            return KeyPairStatus(
                configured=False,
                partial=True,
                error="Half-configured Delta India credentials: both DELTA_INDIA_API_KEY and DELTA_INDIA_API_SECRET are required.",
            )
        return KeyPairStatus(configured=False, partial=False)

    @property
    def testnet_key_status(self) -> KeyPairStatus:
        has_key = bool(self.delta_testnet_api_key)
        has_sec = bool(self.delta_testnet_api_secret)
        if has_key and has_sec:
            return KeyPairStatus(configured=True, partial=False)
        if has_key or has_sec:
            return KeyPairStatus(
                configured=False,
                partial=True,
                error="Half-configured Delta Testnet credentials: both DELTA_TESTNET_API_KEY and DELTA_TESTNET_API_SECRET are required.",
            )
        return KeyPairStatus(configured=False, partial=False)

    @property
    def allowed_origins(self) -> set[str]:
        origins = {
            f"http://127.0.0.1:{self.xray_port}",
            f"http://localhost:{self.xray_port}",
        }
        if self.xray_host not in ("127.0.0.1", "localhost", "0.0.0.0"):
            origins.add(f"http://{self.xray_host}:{self.xray_port}")
        if self.xray_public_origin:
            origins.add(self.xray_public_origin.rstrip("/"))
        return origins

    def redact_text(self, text: str) -> str:
        """Replace any configured secret or key string in arbitrary text."""
        result = text
        for secret_val in (
            self.delta_india_api_key,
            self.delta_india_api_secret,
            self.delta_testnet_api_key,
            self.delta_testnet_api_secret,
            self.xray_session_secret,
        ):
            if secret_val and len(secret_val) >= 4:
                result = result.replace(secret_val, "[REDACTED]")
        return result


def load_settings(
    env_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
    cache_dir: Path | None = None,
) -> Settings:
    """Load settings from optional .env file, with process environment overriding."""
    target_env = env_path if env_path is not None else PROJECT_ROOT / ".env"
    file_values: dict[str, str] = {}
    env_present = target_env.is_file()
    if env_present:
        raw = dotenv_values(target_env)
        for k, v in raw.items():
            if v is not None:
                file_values[k] = v.strip()

    proc_env = os.environ if environ is None else environ

    def get_val(name: str, default: str = "") -> str:
        if name in proc_env:
            return str(proc_env[name]).strip()
        if name in file_values:
            return file_values[name].strip()
        return default

    raw_rate = get_val("XRAY_INR_PER_USD", str(DEFAULT_INR_PER_USD))
    try:
        inr_per_usd = float(raw_rate)
        if inr_per_usd <= 0:
            inr_per_usd = DEFAULT_INR_PER_USD
    except ValueError:
        inr_per_usd = DEFAULT_INR_PER_USD

    raw_port = get_val("XRAY_PORT", "8000")
    try:
        port = int(raw_port)
        if not (1 <= port <= 65535):
            port = 8000
    except ValueError:
        port = 8000

    public_origin = get_val("XRAY_PUBLIC_ORIGIN", "").rstrip("/")
    session_secret = get_val("XRAY_SESSION_SECRET", "") or secrets.token_hex(32)

    return Settings(
        delta_india_api_key=get_val("DELTA_INDIA_API_KEY", ""),
        delta_india_api_secret=get_val("DELTA_INDIA_API_SECRET", ""),
        delta_testnet_api_key=get_val("DELTA_TESTNET_API_KEY", ""),
        delta_testnet_api_secret=get_val("DELTA_TESTNET_API_SECRET", ""),
        xray_inr_per_usd=inr_per_usd,
        xray_host=get_val("XRAY_HOST", "127.0.0.1") or "127.0.0.1",
        xray_port=port,
        xray_public_origin=public_origin,
        xray_session_secret=session_secret,
        env_file_present=env_present,
        cache_dir=cache_dir if cache_dir is not None else DATA_CACHE_DIR,
    )
