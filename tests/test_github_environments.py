"""deploy/github-environments.sh, the idempotent GitHub environment protection script.

A stub ``gh`` first on PATH logs every call (method, path, stdin) and returns canned output per
path, already in the shape the script's ``--jq`` filters produce. Nothing talks to GitHub.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "github-environments.sh"
REPO = "hamdounisabri1/taskflow"
ENVIRONMENTS = ("development", "staging", "production")
CLEAN_MAIN = "1 branch main"


def find_bash() -> str | None:
    if os.name == "nt":  # System32\bash.exe is WSL, not Git Bash
        git_bash = Path(
            os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe"
        )
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


BASH = find_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not available")

STUB_GH = r"""#!/usr/bin/env bash
method=GET
path=""
stdin=""
args=("$@")
for ((i = 1; i < ${#args[@]}; i++)); do
  case "${args[i]}" in
    -X) method="${args[i + 1]}"; i=$((i + 1)) ;;
    --input) stdin="$(cat)"; i=$((i + 1)) ;;
    --jq|--silent) [[ "${args[i]}" == "--jq" ]] && i=$((i + 1)) ;;
    *) path="${args[i]}" ;;
  esac
done
echo "$method $path $stdin" >>"$STUB_LOG"
[[ -z "${STUB_GH_FAIL:-}" ]] || exit 1
env="${path#repos/*/environments/}"
env="${env%%/*}"
key="$(echo "$env" | tr a-z A-Z)"
if [[ "$method" == GET ]]; then
  case "$path" in
    */deployment-branch-policies)
      var="STUB_POLICIES_$key"
      printf '%s\n' "${!var-1 branch main}" ;;
    *)
      var="STUB_ENV_$key"
      default="true true false 0"
      [[ "$env" == production ]] && default="false true false 0"
      printf '%s\n' "${!var-$default}" ;;
  esac
fi
"""


@pytest.fixture
def host(tmp_path: Path) -> Path:
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    stub = stubs / "gh"
    stub.write_bytes(STUB_GH.encode())
    stub.chmod(0o755)
    return tmp_path


def run(
    host: Path, *args: str, **stub_env: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    log = host / "gh.log"
    log.write_text("")
    env = {
        **os.environ,
        "PATH": f"{(host / 'stubs').as_posix()}{os.pathsep}{os.environ['PATH']}",
        "STUB_LOG": log.as_posix(),
        **stub_env,
    }
    assert BASH is not None
    result = subprocess.run(  # noqa: S603 (fixed argv, test only)
        [BASH, SCRIPT.as_posix(), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return result, log.read_text().splitlines()


def test_apply_puts_each_environment_and_only_production_refuses_admin_bypass(host: Path) -> None:
    result, calls = run(host, REPO)
    assert result.returncode == 0, result.stderr
    for env in ENVIRONMENTS:
        bypass = "false" if env == "production" else "true"
        put = [c for c in calls if c.startswith(f"PUT repos/{REPO}/environments/{env} ")]
        assert len(put) == 1
        assert f'"can_admins_bypass":{bypass}' in put[0]
        assert '"reviewers":[]' in put[0]
        assert '"custom_branch_policies":true' in put[0]


def test_apply_posts_main_when_missing_and_not_when_present(host: Path) -> None:
    _, calls = run(host, REPO, STUB_POLICIES_STAGING="")
    posts = [c for c in calls if c.startswith("POST ")]
    assert len(posts) == 1
    assert posts[0].startswith(f"POST repos/{REPO}/environments/staging/deployment-branch-policies")
    assert '"name":"main"' in posts[0]
    _, calls = run(host, REPO)
    assert not [c for c in calls if c.startswith(("POST ", "DELETE "))]


def test_apply_deletes_a_stray_policy(host: Path) -> None:
    _, calls = run(host, REPO, STUB_POLICIES_PRODUCTION="1 branch main\n7 branch *\n8 tag v*")
    deletes = [c.strip() for c in calls if c.startswith("DELETE ")]
    base = f"DELETE repos/{REPO}/environments/production/deployment-branch-policies"
    assert deletes == [f"{base}/7", f"{base}/8"]


def test_check_passes_on_a_clean_state_and_never_writes(host: Path) -> None:
    result, calls = run(host, "--check", REPO)
    assert result.returncode == 0, result.stdout
    assert calls
    assert all(c.startswith("GET ") for c in calls)


@pytest.mark.parametrize(
    ("stub_env", "reason"),
    [
        ({"STUB_ENV_PRODUCTION": "true true false 0"}, "administrators can bypass"),
        ({"STUB_ENV_PRODUCTION": "false true false 1"}, "required reviewers present"),
        ({"STUB_ENV_STAGING": "true false true 0"}, "not a custom policy"),
        ({"STUB_POLICIES_PRODUCTION": "1 branch main\n7 branch *"}, "stray deployment policy 7"),
        ({"STUB_POLICIES_PRODUCTION": "7 branch release"}, "branch main is missing"),
    ],
)
def test_check_fails_on_drift_naming_environment_and_reason(
    host: Path, stub_env: dict[str, str], reason: str
) -> None:
    result, calls = run(host, "--check", REPO, **stub_env)
    assert result.returncode == 1
    environment = next(k for k in stub_env).rsplit("_", 1)[1].lower()
    assert f"::error::{environment}: " in result.stdout
    assert reason in result.stdout
    assert all(c.startswith("GET ") for c in calls)


def test_check_skips_the_policy_list_when_not_custom_and_checks_every_environment(
    host: Path,
) -> None:
    result, calls = run(host, "--check", REPO, STUB_ENV_STAGING="true false true 0")
    assert result.returncode == 1
    assert "::error::staging: deployment branches are not a custom policy" in result.stdout
    assert "== production:" in result.stdout
    assert not any("environments/staging/deployment-branch-policies" in c for c in calls)


@pytest.mark.parametrize("args", [(), ("--check",)])
def test_missing_repository_is_a_usage_error_without_any_gh_call(
    host: Path, args: tuple[str, ...]
) -> None:
    result, calls = run(host, *args)
    assert result.returncode != 0
    assert "usage" in result.stderr
    assert calls == []


@pytest.mark.parametrize("args", [(REPO,), ("--check", REPO)])
def test_a_failing_gh_call_fails_the_script(host: Path, args: tuple[str, ...]) -> None:
    result, calls = run(host, *args, STUB_GH_FAIL="1")
    assert result.returncode != 0
    assert len(calls) == 1
