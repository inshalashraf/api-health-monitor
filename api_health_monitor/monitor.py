"""Endpoint checks and report writers for API Health Monitor."""
from __future__ import annotations

import csv
import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen


@dataclass(frozen=True)
class CheckResult:
    """Health-check result for one endpoint."""
    name: str
    url: str
    checked_at: str
    status_code: int | None
    response_time_ms: float | None
    healthy: bool
    error: str | None = None
    attempts: int = 1
    total_duration_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class _NoRedirectHandler(HTTPRedirectHandler):
    """Keep redirect responses visible to checks that expect a 3xx status."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _finite_number(value: object) -> bool:
    """Return whether value is a finite int/float (excluding booleans)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _valid_http_url(url: str) -> bool:
    """Return whether url is an absolute HTTP(S) URL with a valid host."""
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


def check_endpoint(endpoint: dict[str, Any], *, timeout: float = 5.0,
                   expected_status: int = 200) -> CheckResult:
    """Perform a GET request and measure elapsed time.

    Endpoint options:
      expected_status: overrides the call-wide expected status.
      max_response_time_ms: optional positive latency budget.
      follow_redirects: follow HTTP redirects (default: true).
    """
    if not _finite_number(timeout) or timeout <= 0:
        raise ValueError("timeout must be a finite positive number")
    if isinstance(endpoint, dict):
        name = endpoint.get("name") or endpoint.get("url") or "unnamed"
        url = endpoint.get("url", "")
        endpoint_expected_status = endpoint.get("expected_status", expected_status)
        max_response_time_ms = endpoint.get("max_response_time_ms")
        follow_redirects = endpoint.get("follow_redirects", True)
    else:
        raise ValueError("endpoint must be an object")
    if isinstance(endpoint_expected_status, bool) or not isinstance(endpoint_expected_status, int) or not 100 <= endpoint_expected_status <= 599:
        raise ValueError("expected_status must be an integer between 100 and 599")
    if max_response_time_ms is not None and (
        isinstance(max_response_time_ms, bool)
        or not isinstance(max_response_time_ms, (int, float))
        or not _finite_number(max_response_time_ms)
        or max_response_time_ms <= 0
    ):
        raise ValueError("max_response_time_ms must be a finite positive number")
    if not isinstance(follow_redirects, bool):
        raise ValueError("follow_redirects must be a boolean")

    checked_at = datetime.now(timezone.utc).isoformat()
    if not isinstance(url, str) or not _valid_http_url(url):
        return CheckResult(str(name), str(url), checked_at, None, None, False,
                           "URL must start with http:// or https://")

    request = Request(url, headers={"User-Agent": "api-health-monitor/1.0"}, method="GET")
    started = time.perf_counter()
    try:
        opener = urlopen if follow_redirects else build_opener(_NoRedirectHandler()).open
        with opener(request, timeout=timeout) as response:
            status = response.getcode()
            response.read(1)
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        healthy = status == endpoint_expected_status
        error = None if healthy else f"Expected HTTP {endpoint_expected_status}, received {status}"
        if healthy and max_response_time_ms is not None and elapsed > max_response_time_ms:
            healthy = False
            error = f"Response time {elapsed:.2f} ms exceeded limit of {max_response_time_ms:g} ms"
        return CheckResult(str(name), url, checked_at, status, elapsed, healthy, error, total_duration_ms=elapsed)
    except HTTPError as exc:
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        healthy = exc.code == endpoint_expected_status
        error = None if healthy else f"Expected HTTP {endpoint_expected_status}, received {exc.code}"
        if healthy and max_response_time_ms is not None and elapsed > max_response_time_ms:
            healthy = False
            error = f"Response time {elapsed:.2f} ms exceeded limit of {max_response_time_ms:g} ms"
        exc.close()
        return CheckResult(str(name), url, checked_at, exc.code, elapsed, healthy, error, total_duration_ms=elapsed)
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        reason = getattr(exc, "reason", exc)
        return CheckResult(str(name), url, checked_at, None, elapsed, False, str(reason), total_duration_ms=elapsed)


def load_config(path: str | Path) -> dict[str, Any]:
    """Load and validate endpoint configuration from JSON."""
    with Path(path).open(encoding="utf-8") as handle:
        config = json.load(handle)
    if not isinstance(config, dict):
        raise ValueError("Configuration must be a JSON object")
    endpoints = config.get("endpoints")
    if not isinstance(endpoints, list) or not endpoints:
        raise ValueError("Configuration must contain a non-empty endpoints list")
    for index, endpoint in enumerate(endpoints):
        if not isinstance(endpoint, dict) or not isinstance(endpoint.get("url"), str):
            raise ValueError(f"Endpoint at index {index} must include a URL string")
        if not _valid_http_url(endpoint["url"]):
            raise ValueError(f"Endpoint at index {index} URL must be an absolute HTTP(S) URL with a valid host")
        latency_limit = endpoint.get("max_response_time_ms")
        if latency_limit is not None and (
            isinstance(latency_limit, bool)
            or not isinstance(latency_limit, (int, float))
            or not _finite_number(latency_limit)
            or latency_limit <= 0
        ):
            raise ValueError(f"Endpoint at index {index} max_response_time_ms must be a finite positive number")
        status = endpoint.get("expected_status")
        if status is not None and (
            isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599
        ):
            raise ValueError(f"Endpoint at index {index} expected_status must be an integer between 100 and 599")
        if "follow_redirects" in endpoint and not isinstance(endpoint["follow_redirects"], bool):
            raise ValueError(f"Endpoint at index {index} follow_redirects must be a boolean")
    return config


def run_checks(endpoints: list[dict[str, Any]], *, timeout: float = 5.0,
               expected_status: int = 200) -> list[CheckResult]:
    """Check endpoints in configuration order."""
    return [check_endpoint(item, timeout=timeout, expected_status=expected_status)
            for item in endpoints]


def _summary(results: list[CheckResult]) -> dict[str, int]:
    healthy = sum(item.healthy for item in results)
    return {"total": len(results), "healthy": healthy, "unhealthy": len(results) - healthy}


def write_json_report(results: list[CheckResult], path: str | Path) -> None:
    """Write a timestamped JSON report and aggregate counts."""
    payload = {"generated_at": datetime.now(timezone.utc).isoformat(),
               "summary": _summary(results),
               "results": [item.to_dict() for item in results]}
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, allow_nan=False), encoding="utf-8")


def write_csv_report(results: list[CheckResult], path: str | Path) -> None:
    """Write individual check results to CSV."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fields = list(CheckResult.__dataclass_fields__)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(item.to_dict() for item in results)
