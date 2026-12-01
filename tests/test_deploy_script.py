"""deploy/taskflow-deploy.sh, the SSH forced command on the deploy host.

The script runs under bash with stub ``docker`` and ``flock`` commands first on PATH. The stub logs
every call, so each refusal can assert that nothing was pulled or started. Like sshd, the tests
pass the environment pinned in the key's authorized_keys entry as the script's only argument.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "taskflow-deploy.sh"
DIGEST = "sha256:" + "ab" * 32
OTHER_DIGEST = "sha256:" + "cd" * 32
REF = f"ghcr.io/hamdounisabri1/taskflow@{DIGEST}"
IMAGE_ID = "sha256:" + "11" * 32
ENVIRONMENTS = ("development", "staging", "production")
AUTO = "auto"


def find_bash() -> str | None:
    if os.name == "nt":  # System32\bash.exe is WSL, not Git Bash
        git_bash = Path(
            os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe"
        )
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


BASH = find_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not available")

STUB_DOCKER = r"""#!/usr/bin/env bash
echo "docker $* | TASKFLOW_IMAGE=${TASKFLOW_IMAGE:-} TASKFLOW_PORT=${TASKFLOW_PORT:-}" >>"$STUB_LOG"
case "$1 $2" in
  "pull --quiet") [[ -z "${STUB_PULL_FAIL:-}" ]] || exit 1; echo "$3" ;;
  "image inspect")
    case "$4" in
      *RepoDigests*) echo "${STUB_REPO_DIGEST:-$5}" ;;
      *.Id*) echo "$STUB_IMAGE_ID" ;;
    esac ;;
  "compose --project-name")
    # Like Compose: every subcommand interpolates compose.yml's required ${VAR:?} variables.
    for var in TASKFLOW_IMAGE TASKFLOW_PORT TASKFLOW_SETTINGS; do
      [[ -n "${!var:-}" ]] || { echo "required variable $var is missing a value" >&2; exit 1; }
    done
    case " $* " in *" ps "*) echo "cid123" ;; esac ;;
  "inspect --format")
    case "$3" in
      *State.Running*) echo "${STUB_RUNNING:-true}" ;;
      *.Image*) echo "${STUB_CONTAINER_IMAGE:-$STUB_IMAGE_ID}" ;;
    esac ;;
esac
"""
STUB_FLOCK = r"""#!/usr/bin/env bash
exit "${STUB_FLOCK_RC:-0}"
"""


@pytest.fixture
def host(tmp_path: Path) -> Path:
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in {"docker": STUB_DOCKER, "flock": STUB_FLOCK}.items():
        stub = stubs / name
        stub.write_bytes(body.encode())
        stub.chmod(0o755)
    root = tmp_path / "opt"
    for environment in ENVIRONMENTS:
        (root / environment).mkdir(parents=True)
        (root / environment / "settings.env").write_text("TASKFLOW_FORCE_UNHEALTHY=false\n")
    (root / "compose.yml").write_text("services: {}\n")
    return tmp_path


def deploy(
    host: Path, command: str, key_environment: str | None = AUTO, **stub_env: str
) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the script as sshd would for a key whose authorized_keys entry pins `key_environment`.

    AUTO pins the environment the command names (or development), i.e. the right key.
    """
    if key_environment == AUTO:
        first = command.split(" ", 1)[0]
        key_environment = first if first in ENVIRONMENTS else "development"
    pinned = [] if key_environment is None else [key_environment]
    log = host / "docker.log"
    log.touch()
    env = {
        **os.environ,
        "PATH": f"{(host / 'stubs').as_posix()}{os.pathsep}{os.environ['PATH']}",
        "TASKFLOW_ROOT": (host / "opt").as_posix(),
        "STUB_LOG": log.as_posix(),
        "STUB_IMAGE_ID": IMAGE_ID,
        "SSH_ORIGINAL_COMMAND": command,
        **stub_env,
    }
    assert BASH is not None
    argv = [BASH, SCRIPT.as_posix(), *pinned]
    result = subprocess.run(  # noqa: S603 (fixed argv, test only)
        argv, env=env, capture_output=True, text=True, timeout=30, check=False
    )
    return result, log.read_text()


@pytest.mark.parametrize(
    ("environment", "project", "port"),
    [
        ("development", "taskflow-dev", "8081"),
        ("staging", "taskflow-staging", "8082"),
        ("production", "taskflow-prod", "8083"),
    ],
)
def test_deploys_the_digest_to_the_environment_project(
    host: Path, environment: str, project: str, port: str
) -> None:
    result, calls = deploy(host, f"{environment} {DIGEST}")
    assert result.returncode == 0, result.stderr
    assert f"docker pull --quiet {REF}" in calls
    up = next(line for line in calls.splitlines() if " up " in line)
    assert f"--project-name {project}" in up
    assert f"TASKFLOW_IMAGE={REF} TASKFLOW_PORT={port}" in up
    assert "--pull never" in up
    assert (host / "opt" / environment / "deployed-digest").read_text().strip() == DIGEST


@pytest.mark.parametrize(
    "command",
    [
        "",
        f"dev {DIGEST}",
        f"Production {DIGEST}",
        "development",
        "development sha256:" + "AB" * 32,
        "development sha256:" + "ab" * 31,
        f"development {DIGEST} extra",
        f"development {DIGEST}\nrm -rf /",
        "development $(id)",
        f"development; touch pwned {DIGEST}",
        "../../etc " + DIGEST,
        "development *",
        f"development {DIGEST}\r",
        f"development\t{DIGEST} x",
    ],
)
def test_refuses_any_other_command_before_touching_docker(host: Path, command: str) -> None:
    result, calls = deploy(host, command)
    assert result.returncode != 0
    assert "taskflow-deploy: error:" in result.stderr
    assert calls == ""
    assert not (host / "pwned").exists()


def test_a_key_deploys_only_to_its_own_environment(host: Path) -> None:
    result, calls = deploy(host, f"production {DIGEST}", key_environment="development")
    assert result.returncode != 0
    assert "this key deploys only to development" in result.stderr
    assert calls == ""


@pytest.mark.parametrize("key_environment", [None, "prod", "production extra"])
def test_a_key_without_a_valid_pinned_environment_is_refused(
    host: Path, key_environment: str | None
) -> None:
    result, calls = deploy(host, f"production {DIGEST}", key_environment=key_environment)
    assert result.returncode != 0
    assert "taskflow-deploy: error:" in result.stderr
    assert calls == ""


def test_a_held_lock_fails_before_docker(host: Path) -> None:
    result, calls = deploy(host, f"staging {DIGEST}", STUB_FLOCK_RC="1")
    assert result.returncode != 0
    assert "still running" in result.stderr
    assert calls == ""


def test_a_failed_pull_fails_before_compose(host: Path) -> None:
    result, calls = deploy(host, f"staging {DIGEST}", STUB_PULL_FAIL="1")
    assert result.returncode != 0
    assert "could not pull" in result.stderr
    assert "compose" not in calls


def test_a_digest_mismatch_fails_before_compose(host: Path) -> None:
    other = f"ghcr.io/hamdounisabri1/taskflow@{OTHER_DIGEST}"
    result, calls = deploy(host, f"production {DIGEST}", STUB_REPO_DIGEST=other)
    assert result.returncode != 0
    assert "digest mismatch" in result.stderr
    assert "compose" not in calls
    assert not (host / "opt" / "production" / "deployed-digest").exists()


@pytest.mark.parametrize(
    ("stub_env", "message"),
    [
        ({"STUB_RUNNING": "false"}, "not running"),
        ({"STUB_CONTAINER_IMAGE": "sha256:" + "22" * 32}, "not the pulled image"),
    ],
)
def test_a_container_that_is_not_the_new_release_fails(
    host: Path, stub_env: dict[str, str], message: str
) -> None:
    result, _ = deploy(host, f"development {DIGEST}", **stub_env)
    assert result.returncode != 0
    assert message in result.stderr
    assert not (host / "opt" / "development" / "deployed-digest").exists()


def test_an_uninstalled_environment_fails(host: Path) -> None:
    shutil.rmtree(host / "opt" / "staging")
    result, calls = deploy(host, f"staging {DIGEST}")
    assert result.returncode != 0
    assert "is not set up" in result.stderr
    assert calls == ""
