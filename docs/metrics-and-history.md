# Health-check metrics and history

This project reports three different views of a check:

- `response_time_ms` measures the final HTTP request. It does not include time spent waiting between retries.
- `total_duration_ms` measures the complete check, including every attempt and exponential-backoff delay.
- `attempts` counts the HTTP/network attempts made for the endpoint.

The JSONL history stores one record per endpoint check. Historical uptime is the percentage of recorded checks marked healthy; it is an all-time value for the selected history file, not a rolling window. Average response latency excludes checks whose latency could not be measured (for example, an invalid URL). A missing history file is treated as an empty history, while malformed records are rejected with a line number so the data can be repaired instead of silently ignored.

## Reproducible local check

Run the unit suite with:

```bash
python -m unittest discover -s tests -v
```

Use a separate `--history` path when you want to isolate a test run from production history. Only monitor endpoints you own or are authorized to check.


## Historical latency percentiles

Each endpoint summary includes p95 response latency. The monitor uses the nearest-rank definition: sort measured response times in ascending order and select rank `ceil(0.95 × n)`. This is deterministic, dependency-free, and easy to compare across runs. Checks without a measurable latency are excluded. For fewer than 20 samples, p95 is necessarily a coarse estimate; collect more observations before treating it as a stable service-level indicator.

The history reader rejects negative, non-numeric, boolean, NaN, and infinite latency values so invalid measurements cannot corrupt aggregate statistics.

## Docker

The supplied Dockerfile builds a minimal Python 3.12 image. Mount `config/` and `reports/` to provide endpoint configuration and persist generated reports/history outside the container.


## Redirect handling

HTTP redirects are followed by default, matching normal browser/client behavior. To monitor a redirect response itself (for example, to assert that an HTTP endpoint returns 301), set `"follow_redirects": false` for that endpoint. The endpoint's `expected_status` is then compared with the original redirect status.

## Endpoint configuration validation

Endpoint URLs must be absolute HTTP or HTTPS URLs with a valid host. Embedded URL credentials are rejected so they cannot accidentally appear in reports or logs. Per-endpoint `expected_status`, `max_response_time_ms`, and `follow_redirects` values are validated before monitoring starts. The lower-level check and retry functions also validate their timing arguments when called directly.
