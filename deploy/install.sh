#!/usr/bin/env bash
# One-time (and idempotent) setup of a TaskFlow deploy host. Run as root on the VPS:
#   bash install.sh <development.pub> <staging.pub> <production.pub>
# It creates the deploy user, installs the forced-command script and the Compose file under
# /opt/taskflow (owned by root, so the deploy user can't change them), one directory per
# environment, and one authorized_keys entry per environment key. Each entry can only run
# taskflow-deploy for its own environment, so the development key can never deploy production.
# Re-run it after changing compose.yml or taskflow-deploy.sh. Existing settings.env files are kept.
set -euo pipefail

readonly DEPLOY_USER="taskflow-deploy"
readonly ROOT="/opt/taskflow"
readonly ENVIRONMENTS=(development staging production)
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly HERE

die() {
  echo "install: error: $*" >&2
  exit 1
}

[[ "$(id -u)" -eq 0 ]] || die "run as root"
[[ $# -eq 3 ]] || die "usage: bash install.sh <development.pub> <staging.pub> <production.pub>"
declare -A pubkeys=()
files=("$@")
for i in 0 1 2; do
  file="${files[i]}"
  [[ -f "$file" ]] || die "$file not found"
  key="$(<"$file")"
  [[ "$key" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [^[:cntrl:]]*)?$ ]] ||
    die "$file is not a single ssh-ed25519 public key"
  pubkeys["${ENVIRONMENTS[i]}"]="$key"
done
[[ "${pubkeys[development]}" != "${pubkeys[staging]}" &&
  "${pubkeys[development]}" != "${pubkeys[production]}" &&
  "${pubkeys[staging]}" != "${pubkeys[production]}" ]] ||
  die "use a different key for each environment"
command -v docker >/dev/null || die "Docker is not installed"
docker compose version >/dev/null 2>&1 || die "the Docker Compose plugin is not installed"
command -v flock >/dev/null || die "flock (util-linux) is not installed"

if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
  # A real shell is needed: sshd runs the forced command through the user's login shell.
  useradd --system --create-home --shell /bin/bash "$DEPLOY_USER"
fi
# The docker group is root-equivalent; the keys' forced commands are what limit it to deploys.
usermod --append --groups docker "$DEPLOY_USER"

install -d -o root -g root -m 0755 "$ROOT" "$ROOT/bin"
install -o root -g root -m 0755 "$HERE/taskflow-deploy.sh" "$ROOT/bin/taskflow-deploy"
install -o root -g root -m 0644 "$HERE/compose.yml" "$ROOT/compose.yml"
for environment in "${ENVIRONMENTS[@]}"; do
  # The deploy user writes the lock and deployed-digest files here; settings.env stays root's.
  install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" -m 0755 "$ROOT/$environment"
  if [[ ! -f "$ROOT/$environment/settings.env" ]]; then
    printf '%s\n' "# TaskFlow settings for ${environment} (see the TaskFlow README)." \
      "TASKFLOW_FORCE_UNHEALTHY=false" >"$ROOT/$environment/settings.env"
    chown root:root "$ROOT/$environment/settings.env"
    chmod 0644 "$ROOT/$environment/settings.env"
  fi
done

# Root owns .ssh and authorized_keys (sshd's StrictModes accepts root), so the deploy user can't
# widen its own keys.
home="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)"
install -d -o root -g root -m 0755 "$home/.ssh"
for environment in "${ENVIRONMENTS[@]}"; do
  printf 'restrict,command="%s %s" %s\n' "$ROOT/bin/taskflow-deploy" "$environment" \
    "${pubkeys[$environment]}"
done >"$home/.ssh/authorized_keys"
chown root:root "$home/.ssh/authorized_keys"
chmod 0644 "$home/.ssh/authorized_keys"

echo "install: done. Deploy user: ${DEPLOY_USER}. Health URLs: http://<this host>:8081|8082|8083/health"
echo "install: open TCP 8081-8083 in the firewall (ufw and the provider's panel)."
echo "install: host key fingerprint (compare with ssh-keyscan from your machine):"
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
