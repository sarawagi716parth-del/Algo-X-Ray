"""Read-only HMAC-SHA256 authentication verification for Delta India and Testnet."""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from backend.delta.client import USER_AGENT, DeltaAPIError, DeltaReadOnlyClient
from backend.delta.models import AuthCheckStatus, AuthState
from backend.settings import DELTA_INDIA_BASE_URL, DELTA_TESTNET_BASE_URL, Settings


def compute_delta_signature(secret: str, method: str, timestamp_str: str, path: str, query: str = "", body: str = "") -> str:
    """Compute Delta Exchange HMAC-SHA256 hex digest.

    Signature payload: method + timestamp + path + ('?' + query if query else '') + body
    """
    q_part = f"?{query}" if query and not query.startswith("?") else query
    prehash = f"{method.upper()}{timestamp_str}{path}{q_part}{body}"
    return hmac.new(secret.encode("utf-8"), prehash.encode("utf-8"), hashlib.sha256).hexdigest()


def _parse_server_clock_skew(headers: dict[str, str], local_now: datetime) -> float | None:
    raw_date = headers.get("date")
    if not raw_date:
        return None
    try:
        server_dt = parsedate_to_datetime(raw_date)
        if server_dt.tzinfo is None:
            server_dt = server_dt.replace(tzinfo=timezone.utc)
        return (local_now - server_dt.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError):
        return None


async def verify_read_only_key(
    client: DeltaReadOnlyClient,
    settings: Settings,
    environment: str = "india_production",
) -> AuthCheckStatus:
    """Execute GET /v2/wallet/balances, validate shape in memory, and discard all private payload fields."""
    if environment == "india_production":
        base_url = DELTA_INDIA_BASE_URL
        key = settings.delta_india_api_key
        secret = settings.delta_india_api_secret
        pair_status = settings.india_key_status
    elif environment == "india_testnet":
        base_url = DELTA_TESTNET_BASE_URL
        key = settings.delta_testnet_api_key
        secret = settings.delta_testnet_api_secret
        pair_status = settings.testnet_key_status
    else:
        raise ValueError(f"Unsupported environment: {environment}")

    now_utc = datetime.now(timezone.utc)

    if pair_status.partial:
        return AuthCheckStatus(
            environment=environment,
            state=AuthState.SETUP_ERROR,
            last_checked_utc=now_utc,
            error_category="partial_credentials",
            message=pair_status.error or "Half-configured credentials.",
        )

    if not pair_status.configured:
        msg = (
            "Public market data only — Delta India read-only key not configured."
            if environment == "india_production"
            else "Testnet credentials not configured"
        )
        return AuthCheckStatus(
            environment=environment,
            state=AuthState.PENDING_KEY,
            last_checked_utc=now_utc,
            error_category=None,
            message=msg,
        )

    path = "/v2/wallet/balances"
    last_err: DeltaAPIError | None = None
    # Re-sign on bounded retry because Delta signatures have a 5-second validity window.
    for attempt in range(2):
        ts_str = str(int(time.time()))
        sig = compute_delta_signature(secret=secret, method="GET", timestamp_str=ts_str, path=path)
        headers = {
            "api-key": key,
            "signature": sig,
            "timestamp": ts_str,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        try:
            payload, resp_headers = await client.get_json(
                base_url=base_url,
                path=path,
                extra_headers=headers,
                max_retries=0,
                allow_empty_result=True,
            )
            skew = _parse_server_clock_skew(resp_headers, datetime.now(timezone.utc))
            result = payload.get("result")
            # Validate expected shape in memory, then immediately discard without logging/retaining.
            if not isinstance(result, list):
                return AuthCheckStatus(
                    environment=environment,
                    state=AuthState.FAILED,
                    last_checked_utc=datetime.now(timezone.utc),
                    error_category="invalid_payload_shape",
                    message="Authenticated response shape unexpected; private payload discarded.",
                    clock_skew_seconds=skew,
                )
            del payload
            del result
            verified_at = datetime.now(timezone.utc)
            return AuthCheckStatus(
                environment=environment,
                state=AuthState.VERIFIED,
                last_checked_utc=verified_at,
                last_verified_utc=verified_at,
                error_category=None,
                message="Read-only key verified (balances discarded in memory).",
                clock_skew_seconds=skew,
            )
        except DeltaAPIError as exc:
            last_err = exc
            if exc.category in ("timeout", "network_error", "upstream_5xx") and attempt == 0:
                continue
            break

    assert last_err is not None
    skew = _parse_server_clock_skew(last_err.response_headers, datetime.now(timezone.utc))
    err_msg = settings.redact_text(str(last_err))
    err_code = (last_err.error_code or "").lower()
    if last_err.category == "auth_or_permission_denied":
        if "invalid_api_key" in err_code:
            cat = "invalid_api_key"
            guidance = (
                "HTTP 401 invalid_api_key on api.india.delta.exchange: key does not exist or is inactive in "
                "Delta Exchange India Production (check you did not paste a Testnet/Global key or a revoked/truncated key)."
            )
        elif "expired" in err_code:
            cat = "expired_signature"
            guidance = (
                f"HTTP {last_err.status_code} {last_err.error_code}: signature timestamp outside 5s window. "
                "Sync laptop UTC clock (w32tm /resync)."
            )
        elif "signature" in err_code:
            cat = "signature_mismatch"
            guidance = (
                f"HTTP {last_err.status_code} {last_err.error_code}: check DELTA_INDIA_API_SECRET and UTC clock sync."
            )
        elif "ip" in err_code or "whitelist" in err_code:
            cat = "ip_not_whitelisted"
            guidance = (
                f"HTTP {last_err.status_code} {last_err.error_code}: update API key IP allowlist to current outgoing public IP."
            )
        elif "permission" in err_code or last_err.status_code == 403:
            cat = "permission_denied"
            guidance = (
                f"HTTP {last_err.status_code} ({last_err.error_code}): enable 'Read Data' permission on the API key (keep trading disabled)."
            )
        else:
            cat = f"auth_http_{last_err.status_code}_{err_code or 'unknown'}"
            guidance = (
                f"Auth rejected ({err_msg}). Check key environment (India Production), Read Data permission, "
                "IP allowlist, and UTC clock sync."
            )
    elif last_err.category == "redirect_refused":
        cat = "redirect_refused"
        guidance = "Private request refused redirect."
    else:
        cat = last_err.category
        guidance = f"Verification error ({last_err.category}): {err_msg}"

    return AuthCheckStatus(
        environment=environment,
        state=AuthState.FAILED,
        last_checked_utc=datetime.now(timezone.utc),
        error_category=cat,
        message=guidance,
        clock_skew_seconds=skew,
    )
