#!/usr/bin/env bash
# TaskFlow deploy, run on the deploy host as the SSH *forced command* of one environment's key:
#   authorized_keys: restrict,command="/opt/taskflow/bin/taskflow-deploy staging" ssh-ed25519 AAAA...
# Each environment has its own key, and the environment is fixed in authorized_keys ($1), so a
# development or staging key (and the GitHub environment holding it) can never deploy production.
# sshd never runs the client's command line. This script reads it from SSH_ORIGINAL_COMMAND as
# exactly "<environment> <image digest>". The environment must equal the key's own, and both are
# validated. A leaked key can only deploy a TaskFlow digest to its own environment.
#
# Steps: validate → lock the environment → pull by digest → check the pulled image carries that
# digest → compose up → check the container runs the pulled image. It does not wait for /health:
# ReleaseGuard verifies health from outside, so an unhealthy release deploys and is caught there.
set -euo pipefail

readonly IMAGE_REPO="ghcr.io/hamdounisabri1/taskflow"
# TASKFLOW_ROOT exists for the tests. sshd doesn't pass client environment variables
# (PermitUserEnvironment is off by default), so a client can't change it.
readonly ROOT="${TASKFLOW_ROOT:-/opt/taskflow}"
readonly USAGE="expected '<environment> <sha256:64 hex>'"

die() {
  echo "taskflow-deploy: error: $*" >&2
  exit 1
}
log() { echo "taskflow-deploy: $*"; }

[[ $# -eq 1 ]] || die "the key's environment must be fixed in authorized_keys (see deploy/README.md)"
readonly key_environment="$1"
case "$key_environment" in
  development) project=taskflow-dev port=8081 ;;
  staging) project=taskflow-staging port=8082 ;;
  production) project=taskflow-prod port=8083 ;;
  *) die "authorized_keys names an unknown environment" ;;
esac

cmd="${SSH_ORIGINAL_COMMAND:-}"
[[ -n "$cmd" ]] || die "no command given; $USAGE"
[[ "$cmd" != *$'\n'* ]] || die "the command must be one line; $USAGE"
read -r environment digest extra <<<"$cmd" || true
[[ -z "${extra:-}" ]] || die "too many arguments; $USAGE"
[[ "${environment:-}" == "$key_environment" ]] ||
  die "this key deploys only to ${key_environment}; $USAGE"
[[ "${digest:-}" =~ ^sha256:[0-9a-f]{64}$ ]] || die "invalid image digest; $USAGE"

readonly ref="${IMAGE_REPO}@${digest}"
readonly env_dir="${ROOT}/${environment}"
[[ -d "$env_dir" && -f "${env_dir}/settings.env" && -f "${ROOT}/compose.yml" ]] ||
  die "${env_dir} is not set up; run deploy/install.sh on this host"

# One deploy per environment at a time (ReleaseGuard already allows one active deployment).
exec 9>"${env_dir}/.lock"
flock -w 120 9 || die "another deploy to ${environment} is still running"

log "pulling ${ref}"
docker pull --quiet "$ref" >/dev/null ||
  die "could not pull ${ref} (does the digest exist, and is the GHCR package public?)"

repo_digests="$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$ref")"
grep -qxF "$ref" <<<"$repo_digests" ||
  die "digest mismatch: the pulled image does not carry ${digest}"
image_id="$(docker image inspect --format '{{.Id}}' "$ref")"

log "starting ${project} on port ${port}"
# Compose interpolates compose.yml for every subcommand (ps included), so these stay exported.
export TASKFLOW_IMAGE="$ref" TASKFLOW_PORT="$port" TASKFLOW_SETTINGS="${env_dir}/settings.env"
compose=(docker compose --project-name "$project" --file "${ROOT}/compose.yml")
"${compose[@]}" up --detach --no-build --pull never --remove-orphans

container="$("${compose[@]}" ps --quiet app)" || die "${project}: compose ps failed"
[[ -n "$container" ]] || die "${project}: no app container after compose up"
[[ "$(docker inspect --format '{{.State.Running}}' "$container")" == "true" ]] ||
  die "${project}: the app container is not running"
[[ "$(docker inspect --format '{{.Image}}' "$container")" == "$image_id" ]] ||
  die "${project}: the running container is not the pulled image"

printf '%s\n' "$digest" >"${env_dir}/deployed-digest"
log "deployed ${digest} to ${environment} (${project}, port ${port})"
