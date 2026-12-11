# syntax=docker/dockerfile:1
# TaskFlow: standard library only, so there is no dependency stage.
# The build stage compiles bytecode; the runtime stage copies only the app and runs it as non-root.

ARG PYTHON_IMAGE=python:3.12-slim

FROM ${PYTHON_IMAGE} AS build
WORKDIR /src
COPY taskflow/ taskflow/
RUN python -m compileall -q taskflow

FROM ${PYTHON_IMAGE} AS runtime
# The version shown by / and /health; CI passes the release version.
ARG APP_VERSION=dev
# Set only by ci.yml for a vX.Y.Z-unhealthy tag: bakes the demo bad release (/health 503) into
# this image. A separate variable, so the host's TASKFLOW_FORCE_UNHEALTHY=false can't cancel it.
# Never put it in settings.env.
ARG UNHEALTHY_BUILD=false
ENV APP_VERSION=${APP_VERSION} \
    TASKFLOW_BUILD_UNHEALTHY=${UNHEALTHY_BUILD} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080
# Take the Debian security fixes the base image doesn't have yet, so Trivy's HIGH/CRITICAL gate
# (ci.yml) only fails on findings nobody can fix.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 taskflow \
    && useradd --system --uid 10001 --gid taskflow --no-create-home --shell /usr/sbin/nologin taskflow
WORKDIR /app
COPY --from=build --chown=root:root /src/taskflow/ taskflow/
USER 10001:10001
EXPOSE 8080
# Docker's own check only; ReleaseGuard verifies /health over HTTP from outside.
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import os,urllib.request,sys; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/health', timeout=2); sys.exit(0)"]
CMD ["python", "-m", "taskflow"]
