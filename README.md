# API Health Monitor

An API availability and performance monitoring platform with an authenticated FastAPI service, SQLite persistence, historical uptime analytics, webhook alerts, and a command-line monitoring client.

## Features

- Authenticated REST API using an environment-configured API key in the X-API-Key header.
- Register, list, and delete HTTP(S) monitoring targets.
- Trigger an on-demand health check for any registered target.
- Persist every API-triggered check in SQLite with status, latency, and error details.
- Query recent check history with optional target filtering and bounded pagination.
- Per-target uptime percentage, healthy/unhealthy counts, and average response time.
- Existing CLI supports JSON/CSV reports, append-only JSONL history, retries with exponential backoff, latency budgets, and optional JSON webhook alerts.
- Automated unit and API integration tests; Docker image runs the REST API.

## Quick start

Python 3.10+ is required.

    git clone https://github.com/inshalashraf/api-health-monitor.git
    cd api-health-monitor
    python -m venv .venv
    # Windows PowerShell: .venv\Scripts\Activate.ps1
    # macOS/Linux: source .venv/bin/activate
    python -m pip install -e ".[test]"

Set an API key before starting the service. The API fails closed (503 for protected routes) when no key is configured.

Windows PowerShell:

    $env:API_KEY = "replace-with-a-long-random-secret"
    uvicorn api_health_monitor.api:app --reload

macOS/Linux:

    export API_KEY="replace-with-a-long-random-secret"
    uvicorn api_health_monitor.api:app --reload

The service listens at http://127.0.0.1:8000. Interactive OpenAPI documentation is available at http://127.0.0.1:8000/docs. The public liveness endpoint is GET /health; all /api/v1 routes require the X-API-Key header.

Set API_HEALTH_DB to change the SQLite database path (default: data/api-health.db).

## REST API

All examples assume the service is running locally and API_KEY is configured.

    # Liveness check (no authentication)
    curl http://127.0.0.1:8000/health

    # Register an endpoint
    curl -X POST http://127.0.0.1:8000/api/v1/targets \
      -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
      -d '{"name":"Example","url":"https://example.com","expected_status":200,"max_response_time_ms":1500}'

    # List targets
    curl http://127.0.0.1:8000/api/v1/targets -H "X-API-Key: $API_KEY"

    # Trigger and persist a check (replace 1 with the returned target ID)
    curl -X POST http://127.0.0.1:8000/api/v1/targets/1/check -H "X-API-Key: $API_KEY"

    # Read recent history and uptime summaries
    curl "http://127.0.0.1:8000/api/v1/history?limit=50" -H "X-API-Key: $API_KEY"
    curl http://127.0.0.1:8000/api/v1/summary -H "X-API-Key: $API_KEY"

    # Delete a target
    curl -X DELETE http://127.0.0.1:8000/api/v1/targets/1 -H "X-API-Key: $API_KEY"

### Endpoints

| Method | Route | Purpose |
|---|---|---|
| GET | /health | Public liveness check |
| POST | /api/v1/targets | Register a target |
| GET | /api/v1/targets | List targets |
| DELETE | /api/v1/targets/{id} | Delete a target and its checks |
| POST | /api/v1/targets/{id}/check | Run and persist a check |
| GET | /api/v1/history | Recent checks; optional target_id and limit |
| GET | /api/v1/summary | Per-target uptime and latency summary |

## CLI monitoring

The command-line client remains available:

    python -m api_health_monitor.cli

Edit config/endpoints.json to configure endpoints. Useful options:

- --timeout: request timeout in seconds.
- --retries and --retry-delay: transient failure retry policy with exponential backoff.
- --json and --csv: report output paths.
- --history: append-only JSONL history path.
- --webhook-url: send JSON alerts when any endpoint is unhealthy.
- --interval and --max-runs: periodic monitoring and finite run count.

Run continuously every 30 seconds until stopped with Ctrl+C:

    python -m api_health_monitor.cli --interval 30

## Docker

Build and run the REST API:

    docker build -t api-health-monitor .
    docker run --rm -p 8000:8000 \
      -e API_KEY="replace-with-a-long-random-secret" \
      -e API_HEALTH_DB=/data/api-health.db \
      -v api-health-data:/data \
      api-health-monitor

The SQLite database is persisted in the mounted Docker volume.

## Tests

    python -m pip install -e ".[test]"
    python -m unittest discover -s tests -v

GitHub Actions installs the package and test dependencies, then runs the complete test suite on pushes and pull requests.

## Design and limitations

- FastAPI provides request validation and generated OpenAPI documentation.
- SQLite stores registered targets and API-triggered check history; foreign keys cascade when a target is deleted.
- API-key authentication is intended for a single-operator self-hosted deployment. Store the key in environment configuration, never in source control.
- Checks are synchronous and execute in the API worker handling the request. For high-volume monitoring, a background job queue and worker pool would be a logical next step.
- This is a portfolio project, not a managed monitoring service. It does not provide multi-user accounts, role management, distributed agents, or guaranteed alert delivery.
- Only register endpoints you own or are authorized to monitor. Deploy behind HTTPS and use a strong API key; do not expose an unauthenticated instance to the public internet.

## License

MIT
