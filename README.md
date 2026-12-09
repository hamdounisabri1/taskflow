# TaskFlow

A small sample web app that exists to be released by **[ReleaseGuard](https://github.com/hamdounisabri1/releaseguard)**, a deployment approval and rollback manager. TaskFlow is the demo target: its CI registers releases with ReleaseGuard, and ReleaseGuard decides when each release may be deployed to dev, staging and production.

> **Status:** the app and Dockerfile (`SCRUM-35`), the deploy target (`SCRUM-39`), `deploy.yml` (`SCRUM-40`) and `ci.yml` (`SCRUM-38`) are in. One-time VPS and GitHub setup: [deploy/README.md](deploy/README.md).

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

## Workflows

| Workflow | Trigger | What it does |
|---|---|---|
| [`ci.yml`](.github/workflows/ci.yml) | push to `main` or a `v*` tag / PR | Lint and test. Build the image and run a Trivy scan (fixable HIGH/CRITICAL fails the run). On push only: push to GHCR, read the **image digest** from the registry, and register the release at `POST /api/v1/releases/ci` with a **GitHub OIDC token** (no shared secret). Version: the tag's `x.y.z`, or `<pyproject version>-build.<run number>` on `main`. Registration is skipped with a warning while the `RELEASEGUARD_URL` variable is unset; once it's set, a refused registration fails the run |
| [`deploy.yml`](.github/workflows/deploy.yml) | `workflow_dispatch`, only from ReleaseGuard | Inputs `release_id`, `image_digest`, `environment`, `deployment_id`. `run-name: deploy-<deployment_id>`; the job runs in GitHub environment `<environment>`. It checks the digest in GHCR, then SSHes to the VPS, where the key's forced command pulls `ghcr.io/<owner>/taskflow@<digest>`, checks the digest again and starts the `taskflow-dev`, `taskflow-staging` or `taskflow-prod` Compose project ([deploy/](deploy/README.md)). Used for **every** environment **and** for rollback |

There is deliberately no separate rollback workflow: a rollback is a new deployment of an earlier, known-good digest through the same `deploy.yml`.

## Rules

- Deploy **by digest** (`sha256:…`), never by a mutable tag.
- Production is protected twice: ReleaseGuard's approval gate, plus a GitHub environment rule: deployments only from `main`, and no admin bypass on `production` ([deploy/README.md](deploy/README.md#environment-protection)).
- `/health` can be forced to return HTTP 503 with an environment flag, to demo an unhealthy release and its rollback.
- No secrets in the repo: `.env`, `*.pem` and `*.key` are git-ignored.

Work is tracked in ReleaseGuard's Jira project `SCRUM`.
