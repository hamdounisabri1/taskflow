# TaskFlow

A small sample web app that exists to be released by **[ReleaseGuard](https://github.com/hamdounisabri1/releaseguard)**, a deployment approval and rollback manager. TaskFlow is the demo target: its CI registers releases with ReleaseGuard, and ReleaseGuard decides when each release may be deployed to dev, staging and production.

> 🚧 **Status:** the app and its Dockerfile are in (`SCRUM-35`); the workflows arrive next (`SCRUM-38`, `SCRUM-40`).

## Run it

Python 3.12, standard library only ([uv](https://docs.astral.sh/uv/) for the dev tools).

```bash
uv sync && uv run pytest                 # tests, including the forced-503 path
uv run ruff check . && uv run ruff format --check .
uv run python -m taskflow                # http://localhost:8080 and /health

docker build --build-arg APP_VERSION=0.1.0 -t taskflow .
docker run --rm -p 127.0.0.1:8080:8080 taskflow                                   # /health → 200
docker run --rm -p 127.0.0.1:8080:8080 -e TASKFLOW_FORCE_UNHEALTHY=true taskflow  # /health → 503
```

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | Listen port (`HOST` defaults to `0.0.0.0`) |
| `APP_VERSION` | `dev` | Version shown by `/` and `/health`; set at build time with `--build-arg` |
| `TASKFLOW_FORCE_UNHEALTHY` | unset | `true`/`1`/`yes`/`on` makes `/health` return **503** (the unhealthy-release and rollback demo) |

`GET /health` returns `{"status": "ok", "version": "…"}` (200) or `{"status": "unhealthy", …}` (503). The image runs as a non-root user (uid 10001) and has a Docker `HEALTHCHECK` on the same endpoint.

## Role in the demo

```text
push to main → ci.yml builds and pushes an image → registers the release with ReleaseGuard (OIDC)
ReleaseGuard approves → dispatches deploy.yml → health checks /health → (unhealthy) → rollback = deploy.yml with an earlier digest
```

## Workflows (planned)

| Workflow | Trigger | What it does |
|---|---|---|
| `.github/workflows/ci.yml` | push / PR | Lint, test, Trivy scan, build, push to GHCR, capture the **image digest**, then register the release at `POST /api/v1/releases/ci` using a **GitHub OIDC token** (no shared secret) |
| `.github/workflows/deploy.yml` | `workflow_dispatch`, only from ReleaseGuard | Inputs `release_id`, `image_digest`, `environment`, `deployment_id`; `run-name: deploy-<deployment_id>`; job `environment: <environment>`. Pulls `ghcr.io/<owner>/taskflow@<digest>`, checks the digest, deploys. Used for **every** environment **and** for rollback |

There is deliberately no separate rollback workflow: a rollback is a new deployment of an earlier, known-good digest through the same `deploy.yml`.

## Rules

- Deploy **by digest** (`sha256:…`), never by a mutable tag.
- Production is protected twice: ReleaseGuard's approval gate, plus a GitHub `production` environment protection rule.
- `/health` can be forced to return HTTP 503 with an environment flag, to demo an unhealthy release and its rollback.
- No secrets in the repo: `.env`, `*.pem` and `*.key` are git-ignored.

Work is tracked in ReleaseGuard's Jira project `SCRUM`.
