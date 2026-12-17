"""Read-only allowlisted HTTP client for Delta Exchange India and Testnet."""

from __future__ import annotations

import asyncio
import random
import re
from typing import Any

import httpx

from backend.settings import DELTA_INDIA_BASE_URL, DELTA_TESTNET_BASE_URL

USER_AGENT = "AlgoXRay/0.1 (Delta-Hackathon-ReadOnly)"

# Fixed allowlist of outbound GET path patterns. No write methods exist on this client.
ALLOWED_PATH_PATTERNS = (
    re.compile(r"^/v2/products$"),
    re.compile(r"^/v2/tickers$"),
    re.compile(r"^/v2/tickers/(BTCUSD|ETHUSD)$"),
    re.compile(r"^/v2/history/candles$"),
    re.compile(r"^/v2/wallet/balances$"),
)

ALLOWED_HOSTS = {
    DELTA_INDIA_BASE_URL.rstrip("/"),
    DELTA_TESTNET_BASE_URL.rstrip("/"),
}


class DeltaAPIError(RuntimeError):
    """Sanitized Delta Exchange transport or payload error."""

    def __init__(
        self,
        category: str,
        message: str,
        status_code: int | None = None,
        error_code: str | None = None,
        response_headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.category = category
        self.status_code = status_code
        self.error_code = error_code
        self.response_headers = response_headers or {}


class DeltaReadOnlyClient:
    """Strict read-only GET-only client for Delta Exchange endpoints."""

    def __init__(
        self,
        timeout_seconds: float = 12.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout = httpx.Timeout(timeout=timeout_seconds, connect=5.0)
        self._transport = transport

    def _create_client(self, base_url: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=base_url,
            timeout=self._timeout,
            follow_redirects=False,
            verify=True,
            transport=self._transport,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            },
        )

    @staticmethod
    def validate_target(base_url: str, path: str) -> None:
        norm_base = base_url.rstrip("/")
        if norm_base not in ALLOWED_HOSTS:
            raise DeltaAPIError("disallowed_host", f"Host not in Delta allowlist: {norm_base}")
        if not any(pat.match(path) for pat in ALLOWED_PATH_PATTERNS):
            raise DeltaAPIError("disallowed_path", f"Route not in read-only GET allowlist: {path}")

    async def get_json(
        self,
        base_url: str,
        path: str,
        params: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        max_retries: int = 2,
        allow_empty_result: bool = False,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Execute an allowlisted GET request with bounded retries, jitter, and strict payload checks.

        Returns (parsed_json, response_headers).
        """
        self.validate_target(base_url, path)
        last_err: DeltaAPIError | None = None

        async with self._create_client(base_url) as client:
            for attempt in range(max_retries + 1):
                try:
                    resp = await client.get(path, params=params, headers=extra_headers)
                except httpx.TimeoutException:
                    last_err = DeltaAPIError("timeout", f"Request timed out for {path}")
                except httpx.HTTPError as exc:
                    last_err = DeltaAPIError("network_error", f"Network error for {path}: {type(exc).__name__}")
                else:
                    if 300 <= resp.status_code < 400:
                        raise DeltaAPIError(
                            "redirect_refused",
                            f"Refused HTTP {resp.status_code} redirect for {path}",
                            status_code=resp.status_code,
                        )
                    if resp.status_code == 429:
                        retry_after = resp.headers.get("retry-after", "1")
                        try:
                            wait_s = min(5.0, max(0.5, float(retry_after)))
                        except ValueError:
                            wait_s = 1.5
                        last_err = DeltaAPIError("rate_limited", f"HTTP 429 rate limited on {path}", 429)
                        if attempt < max_retries:
                            await asyncio.sleep(wait_s + random.uniform(0.05, 0.25))
                            continue
                        raise last_err
                    if resp.status_code in (401, 403):
                        safe_headers = {k.lower(): v for k, v in resp.headers.items()}
                        err_code = "http_" + str(resp.status_code)
                        try:
                            err_json = resp.json()
                            if isinstance(err_json, dict):
                                err_obj = err_json.get("error")
                                if isinstance(err_obj, dict) and err_obj.get("code"):
                                    err_code = str(err_obj["code"])
                                elif err_json.get("code"):
                                    err_code = str(err_json["code"])
                        except ValueError:
                            pass
                        raise DeltaAPIError(
                            "auth_or_permission_denied",
                            f"HTTP {resp.status_code} ({err_code}) on {path}",
                            status_code=resp.status_code,
                            error_code=err_code,
                            response_headers=safe_headers,
                        )
                    if resp.status_code >= 500:
                        last_err = DeltaAPIError(
                            "upstream_5xx",
                            f"HTTP {resp.status_code} from Delta on {path}",
                            status_code=resp.status_code,
                        )
                    elif resp.status_code != 200:
                        raise DeltaAPIError(
                            "http_error",
                            f"HTTP {resp.status_code} on {path}",
                            status_code=resp.status_code,
                        )
                    else:
                        content_type = resp.headers.get("content-type", "").lower()
                        text = resp.text
                        if "text/html" in content_type or text.lstrip().startswith("<"):
                            raise DeltaAPIError("html_response", f"Unexpected HTML response on {path}", 200)
                        try:
                            payload = resp.json()
                        except ValueError as exc:
                            raise DeltaAPIError("invalid_json", f"Invalid JSON on {path}: {exc}", 200) from exc

                        if not isinstance(payload, dict):
                            raise DeltaAPIError("malformed_payload", f"Expected JSON object on {path}", 200)
                        if payload.get("success") is not True:
                            err_info = payload.get("error") or {}
                            code = err_info.get("code") if isinstance(err_info, dict) else "success_false"
                            raise DeltaAPIError("api_error", f"Delta returned success=false ({code}) on {path}", 200)
                        if "result" not in payload or payload["result"] is None:
                            raise DeltaAPIError("missing_result", f"Missing result field on {path}", 200)
                        if isinstance(payload["result"], list) and len(payload["result"]) == 0 and not allow_empty_result:
                            raise DeltaAPIError("empty_result", f"Empty result array on {path}", 200)
                        return payload, {k.lower(): v for k, v in resp.headers.items()}

                if attempt < max_retries:
                    await asyncio.sleep(0.35 * (2**attempt) + random.uniform(0.05, 0.25))

        assert last_err is not None
        raise last_err
