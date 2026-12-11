# Deploy target: one Compose project per environment, over SSH

`deploy.yml` deploys one image digest to one environment on the VPS. It connects over SSH with that **environment's own deploy key**. In `authorized_keys`, each key is pinned to one environment and to a **forced command**, [`taskflow-deploy.sh`](taskflow-deploy.sh) (`command="/opt/taskflow/bin/taskflow-deploy <environment>"`). A key can only run `<its environment> <sha256 digest>`, and any other command line is refused before Docker is touched. So the development key, and anything that can read the `development` GitHub environment, can never deploy production.

| Environment (`deploy.yml` input) | Compose project | Port | Health URL (for ReleaseGuard) |
|---|---|---|---|
| `development` | `taskflow-dev` | 8081 | `http://<VPS_IP>:8081/health` |
| `staging` | `taskflow-staging` | 8082 | `http://<VPS_IP>:8082/health` |
| `production` | `taskflow-prod` | 8083 | `http://<VPS_IP>:8083/health` |

`deploy.yml` makes these checks first:
- The run was started by ReleaseGuard's GitHub App (`RELEASEGUARD_DISPATCH_ACTOR`).
- The run is less than 30 minutes old. An older run that finally starts may be one ReleaseGuard gave up on, and deploying it could undo a newer deployment.
- The digest exists in GHCR.

Then the host takes these steps:
1. Validate the environment and the digest.
2. Lock the environment.
3. `docker pull ghcr.io/hamdounisabri1/taskflow@<digest>`.
4. Check that the pulled image carries that digest.
5. `docker compose -p <project> up -d`.
6. Check that the container runs the pulled image.

It does **not** wait for `/health`. ReleaseGuard checks health from outside, so a release forced unhealthy still deploys and is reported as *unhealthy*, not *failed*.

## One-time setup

Replace `<VPS_IP>` with your server's public IPv4 address. You'll find it in the provider's panel (Hostinger: hPanel → VPS → Overview), or by running `curl -4 ifconfig.me` on the VPS.

### 1. Create one deploy key per environment (on your machine)

```bash
for env in development staging production; do
  ssh-keygen -t ed25519 -f ~/.ssh/taskflow_deploy_$env -N "" -C "taskflow-deploy-$env"
done
```

Each `~/.ssh/taskflow_deploy_<env>` is a **private** key. It goes only into its own GitHub environment's secret, never into the repo. The `.pub` files go on the VPS.

### 2. Prepare the VPS (once; re-run after changing `deploy/`)

The VPS needs Docker with the Compose plugin (`docker compose version`) and `flock` (part of util-linux, present on Ubuntu and Debian).

```bash
# from the taskflow repo root
ssh root@<VPS_IP> mkdir -p /tmp/tf
scp deploy/install.sh deploy/taskflow-deploy.sh deploy/compose.yml \
  ~/.ssh/taskflow_deploy_{development,staging,production}.pub root@<VPS_IP>:/tmp/tf/
ssh root@<VPS_IP> bash /tmp/tf/install.sh /tmp/tf/taskflow_deploy_development.pub \
  /tmp/tf/taskflow_deploy_staging.pub /tmp/tf/taskflow_deploy_production.pub
```

The three keys must be given in this order: development, staging, production. `install.sh` does the following:
- Creates the `taskflow-deploy` user and adds it to the `docker` group.
- Installs `/opt/taskflow/bin/taskflow-deploy` and `/opt/taskflow/compose.yml`, both owned by root.
- Creates `/opt/taskflow/<environment>/settings.env`.
- Writes one root-owned, restricted `authorized_keys` entry per key, each pinned to its environment.
- Prints the host key fingerprint.

Then open the three ports:

```bash
ssh root@<VPS_IP> 'ufw allow 8081:8083/tcp'   # if ufw is active
```

Also allow TCP 8081–8083 in the provider's firewall, if it has one (Hostinger: hPanel → VPS → Security → Firewall).

### 3. Collect the values

| Name | Where | Value | How to get it |
|---|---|---|---|
| `DEPLOY_HOST` | each environment, **variable** | `<VPS_IP>` | the panel, or `curl -4 ifconfig.me` on the VPS |
| `DEPLOY_USER` | each environment, **variable** | `taskflow-deploy` | created by `install.sh` |
| `DEPLOY_SSH_KEY` | each environment, **secret** | that environment's private key file | `~/.ssh/taskflow_deploy_<env>` from step 1 |
| `DEPLOY_KNOWN_HOSTS` | each environment, **secret** | the VPS host key line | `ssh-keyscan -t ed25519 <VPS_IP>` (see below) |
| `RELEASEGUARD_DISPATCH_ACTOR` | repository **variable** | ReleaseGuard's GitHub App bot login, `<app-slug>[bot]` | the App's slug, from its settings page URL `github.com/settings/apps/<app-slug>` |

Check the host key before you trust it. These two fingerprints must be identical:

```bash
ssh-keyscan -t ed25519 <VPS_IP> 2>/dev/null | ssh-keygen -lf -             # from your machine
ssh root@<VPS_IP> ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub        # on the VPS (also printed by install.sh)
```

### 4. Store them in GitHub

Create the three GitHub environments (`development`, `staging`, `production`) and their protection with `deploy/github-environments.sh hamdounisabri1/taskflow` (see [Environment protection](#environment-protection)). Then set the values on each one:

```bash
R=hamdounisabri1/taskflow
for env in development staging production; do
  gh variable set DEPLOY_HOST --env "$env" --body "<VPS_IP>" -R "$R"
  gh variable set DEPLOY_USER --env "$env" --body "taskflow-deploy" -R "$R"
  gh secret set DEPLOY_SSH_KEY --env "$env" -R "$R" < ~/.ssh/taskflow_deploy_$env
  ssh-keyscan -t ed25519 <VPS_IP> 2>/dev/null | gh secret set DEPLOY_KNOWN_HOSTS --env "$env" -R "$R"
done
```

Repository variables:

```bash
gh variable set RELEASEGUARD_DISPATCH_ACTOR --body "<app-slug>[bot]" -R "$R"   # only this actor may run deploy.yml
gh variable set RELEASEGUARD_OIDC_AUDIENCE --body releaseguard -R "$R"         # = ReleaseGuard's GITHUB_OIDC_AUDIENCE
gh variable set RELEASEGUARD_URL --body https://<releaseguard host> -R "$R"      # only once ReleaseGuard is reachable from GitHub
```

While `RELEASEGUARD_URL` is unset, `ci.yml` builds and pushes the image and skips registration with a warning. To test `deploy.yml` by hand before the App dispatches it, set `RELEASEGUARD_DISPATCH_ACTOR` to your own GitHub login for the test, then set it back.

### 5. Make the image pullable

After the first `ci.yml` run on `main`, make the package public. Go to GitHub → your profile → Packages → `taskflow` → Package settings → Change visibility → **Public**. The repository is public anyway. The VPS then pulls without credentials. If you keep the package private, run `docker login ghcr.io` as `taskflow-deploy` on the VPS with a read-only token instead.

### 6. Tell ReleaseGuard

In ReleaseGuard, set each TaskFlow environment's health URL to `http://<VPS_IP>:8081/health`, `:8082` or `:8083` (see the table above).

## Environment protection

[`github-environments.sh`](github-environments.sh) (needs `gh` logged in as a repo admin, safe to re-run) is the second layer behind ReleaseGuard's approval gate. For each environment it sets:

- **Deployment branches: `main` only.** Any other policy (a stray `*` or a tag pattern) is deleted.
- **No required reviewers, no wait timer.** ReleaseGuard is the approval gate, and a run paused for a reviewer would hit the 30-minute age limit in `deploy.yml`.
- **`production` only: administrators cannot bypass** the rules (`can_admins_bypass: false`).

```bash
deploy/github-environments.sh hamdounisabri1/taskflow            # apply
deploy/github-environments.sh --check hamdounisabri1/taskflow    # read only; prints one ::error:: line per drift, exit 1
```

Failure path: a dispatch of `deploy.yml` from any other branch fails before the job starts ("Branch … is not allowed to deploy to production due to environment protection rules"), so the job never reads the environment's secrets.

## Per-environment settings

`/opt/taskflow/<environment>/settings.env` (root-owned) holds the app settings for that environment. For example, set `TASKFLOW_FORCE_UNHEALTHY=true` in `staging` to make the *environment* unhealthy whatever is deployed (a rollback there stays unhealthy too). For the release-and-rollback demo use an `-unhealthy` tag instead ([README](../README.md#the-unhealthy-release-demo)). A change takes effect on the next deploy.

## Troubleshooting

| `deploy.yml` error | Cause |
|---|---|
| `deploys are started by ReleaseGuard only` | The run wasn't dispatched by `RELEASEGUARD_DISPATCH_ACTOR` (or the variable is unset) |
| `this run was created …s ago` | The run waited more than 30 minutes before starting; request a new deployment in ReleaseGuard |
| `deploy host … is unreachable` | Wrong `DEPLOY_HOST`, the VPS is down, or port 22 is blocked |
| `Host key verification failed` | `DEPLOY_KNOWN_HOSTS` is missing or stale (the VPS was rebuilt) |
| `Permission denied (publickey)` | `DEPLOY_SSH_KEY` isn't the key given to `install.sh` for this environment |
| `this key deploys only to …` | An environment holds another environment's key |
| `could not pull …` | The digest doesn't exist in GHCR, or the package is still private |
| `digest mismatch` | The registry served an image that doesn't carry the requested digest |
| `… is not set up` | `install.sh` hasn't been run on this host |
