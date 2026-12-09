#!/usr/bin/env bash
# Protect TaskFlow's GitHub environments (second layer behind ReleaseGuard's approval gate).
# Idempotent: safe to re-run. Needs `gh` logged in as a repo admin.
#
#   deploy/github-environments.sh hamdounisabri1/taskflow            # apply
#   deploy/github-environments.sh --check hamdounisabri1/taskflow    # read only; exit 1 on drift
#
# For development, staging and production:
# 1. Deployment branches: a custom policy allowing exactly the branch `main`. Any other policy
#    (a stray `*` or a tag pattern) is deleted, so a dispatch from another branch fails before
#    the job starts and never reads the environment's secrets.
# 2. No required reviewers and no wait timer: ReleaseGuard is the approval gate, and a run
#    paused for a reviewer would hit the 30-minute age limit in deploy.yml.
# 3. `production` only: administrators can NOT bypass the rules.
set -euo pipefail

check=0
if [[ "${1:-}" == "--check" ]]; then
  check=1
  shift
fi
repo="${1:-}"
if [[ -z "$repo" ]]; then
  echo "usage: github-environments.sh [--check] <owner/repo>" >&2
  exit 2
fi

environments=(development staging production)
drift=0

report() {
  echo "::error::$1: $2"
  drift=1
}

apply_environment() {
  local env="$1" bypass=true have_main=0 id type name policies
  [[ "$env" == "production" ]] && bypass=false
  echo "== $repo: $env"
  printf '{"wait_timer":0,"reviewers":[],"prevent_self_review":false,"can_admins_bypass":%s,"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}' "$bypass" |
    gh api -X PUT "repos/$repo/environments/$env" --input - --silent
  policies="$(gh api "repos/$repo/environments/$env/deployment-branch-policies" \
    --jq '.branch_policies[] | "\(.id) \(.type) \(.name)"')"
  while read -r id type name; do
    [[ -n "$id" ]] || continue
    if [[ "$type" == "branch" && "$name" == "main" && "$have_main" == 0 ]]; then
      have_main=1
    else
      gh api -X DELETE "repos/$repo/environments/$env/deployment-branch-policies/$id" --silent
    fi
  done <<<"$policies"
  if [[ "$have_main" == 0 ]]; then
    printf '{"name":"main","type":"branch"}' |
      gh api -X POST "repos/$repo/environments/$env/deployment-branch-policies" --input - --silent
  fi
}

check_environment() {
  local env="$1" line bypass custom protected reviewers policies id type name have_main=0
  line="$(gh api "repos/$repo/environments/$env" --jq \
    '"\(.can_admins_bypass) \(.deployment_branch_policy.custom_branch_policies) \(.deployment_branch_policy.protected_branches) \([.protection_rules[]? | select(.type=="required_reviewers")] | length)"')"
  read -r bypass custom protected reviewers <<<"$line"
  echo "== $env: bypass=$bypass custom_branch_policies=$custom protected_branches=$protected reviewers=$reviewers"
  # The policy list exists only for a custom policy (GitHub answers 404 otherwise, which set -e
  # would turn into a raw error before the drift is reported).
  policies=""
  if [[ "$custom" == "true" ]]; then
    policies="$(gh api "repos/$repo/environments/$env/deployment-branch-policies" \
      --jq '.branch_policies[] | "\(.id) \(.type) \(.name)"')"
    echo "$policies"
  fi
  [[ "$reviewers" == "0" ]] || report "$env" "required reviewers present ($reviewers)"
  [[ "$custom" == "true" && "$protected" == "false" ]] || report "$env" "deployment branches are not a custom policy"
  if [[ "$env" == "production" && "$bypass" != "false" ]]; then
    report "$env" "administrators can bypass the protection rules (can_admins_bypass=$bypass)"
  fi
  while read -r id type name; do
    [[ -n "$id" ]] || continue
    if [[ "$type" == "branch" && "$name" == "main" && "$have_main" == 0 ]]; then
      have_main=1
    else
      report "$env" "stray deployment policy $id ($type $name)"
    fi
  done <<<"$policies"
  [[ "$have_main" == 1 ]] || report "$env" "deployment policy for branch main is missing"
}

for env in "${environments[@]}"; do
  if [[ "$check" == 1 ]]; then
    check_environment "$env"
  else
    apply_environment "$env"
  fi
done

if [[ "$check" == 1 ]]; then
  if [[ "$drift" == 1 ]]; then
    exit 1
  fi
  echo "environment protection is as expected"
fi
