"""The backup service is opt-in, gets only its own settings, and is built from pinned images."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVICES = yaml.safe_load((ROOT / "deploy/docker/compose.yml").read_text("utf-8"))["services"]
DOCKERFILE = (ROOT / "deploy/docker/backup.Dockerfile").read_text("utf-8")
WORKFLOW = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
_settings = re.search(
    r"^SETTINGS = \((.*?)^\)", (ROOT / "scripts/backup.py").read_text("utf-8"), re.M | re.S
)
assert _settings
SETTINGS = re.findall(r'"(\w+)"', _settings.group(1))


def test_only_the_backup_service_is_behind_a_profile() -> None:
    assert [name for name, s in SERVICES.items() if "profiles" not in s] == ["app", "caddy"]
    assert SERVICES["backup"]["profiles"] == ["backup"]


def test_backup_and_app_do_not_start_each_other() -> None:
    """`compose run backup restore` starts dependencies, and restore needs the app stopped."""
    assert "depends_on" not in SERVICES["backup"]
    assert all("backup" not in s.get("depends_on", {}) for s in SERVICES.values())


def test_backup_gets_its_settings_and_no_secret_of_the_app() -> None:
    assert "env_file" not in SERVICES["backup"]
    environment = SERVICES["backup"]["environment"]
    assert set(environment) == {"DATA_DIR", "BACKUP_APP_ADDR", *SETTINGS}
    for name in SETTINGS:  # `:-`: compose prints no warning when it is unset
        assert environment[name] == f"${{{name}:-}}"


def test_caddy_gets_nothing_from_the_env_file() -> None:
    assert "env_file" not in SERVICES["caddy"]
    assert set(SERVICES["caddy"]["environment"]) == {"PUBLIC_URL"}


def test_backup_comes_back_after_a_reboot() -> None:
    """`on-failure` would not: docker then restarts it only after an error, not after a boot."""
    assert SERVICES["backup"]["restart"] == "unless-stopped"


def test_the_health_check_looks_for_the_file_a_failure_leaves() -> None:
    marker = re.search(
        r'^FAILED = Path\("(.+)"\)', (ROOT / "scripts/backup.py").read_text("utf-8"), re.M
    )
    check = re.search(r'^HEALTHCHECK .*CMD \["test", "!", "-e", "(.+)"\]$', DOCKERFILE, re.M)
    assert marker and check
    assert marker.group(1) == check.group(1)
    assert "--retries=1" in check.group(0)  # the file is a fact, not a flaky answer


def test_the_app_never_sees_the_bucket_keys() -> None:
    environment = SERVICES["app"]["environment"]
    assert environment["BACKUP_S3_ACCESS_KEY_ID"] == ""
    assert environment["BACKUP_S3_SECRET_ACCESS_KEY"] == ""


def test_backup_runs_as_the_apps_user() -> None:
    app = (ROOT / "deploy/docker/Dockerfile").read_text("utf-8")
    uid = re.search(r"useradd .*--uid (\d+)", app)
    assert uid and f"--uid {uid.group(1)} " in DOCKERFILE


_PINNED = re.compile(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}")


def test_backup_images_are_pinned_by_version_and_digest() -> None:
    images = re.findall(r"^(?:FROM |COPY --from=)(\S+)", DOCKERFILE, re.M)
    images += re.findall(r"^\s*MINIO_IMAGE: (\S+)$", WORKFLOW, re.M)
    assert len(images) == 3
    assert all(_PINNED.fullmatch(image) for image in images), images


def test_backup_image_is_built_from_files_that_exist() -> None:
    [copied] = re.findall(r"^COPY (?!--from)(.+) /app/$", DOCKERFILE, re.M)
    assert [Path(name).name for name in copied.split()] == ["backup.py", "released.txt"]
    assert all((ROOT / name).is_file() for name in copied.split())


@pytest.mark.parametrize("name", SETTINGS)
def test_every_setting_is_in_the_env_example_and_unset(name: str) -> None:
    example = (ROOT / ".env.example").read_text("utf-8").splitlines()
    assert f"{name}=" in example
    assert (
        "COMPOSE_PROFILES=backup" not in example
    )  # commented out: copying the file changes nothing


def test_ci_round_trip_needs_no_repository_secret() -> None:
    assert "\n  backup:\n" in WORKFLOW
    assert "secrets." not in WORKFLOW


def test_ci_round_trip_covers_photos() -> None:
    """The container job is the only place the real image and rclone meet the photo code."""
    for step in ("photos stored: 2 new", "photos: all 2 are here already", "not uploaded"):
        assert step in WORKFLOW
    assert "lifeboard.db photos" in WORKFLOW  # restore onto an empty volume brings them back
