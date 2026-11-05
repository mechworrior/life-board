from datetime import timedelta

import pytest
from sqlmodel import Session, select

from lifeboard import cli
from lifeboard.core.auth import CSRF_HEADER, hash_token
from lifeboard.core.auth_models import CoreSetupToken, utcnow
from lifeboard.core.db import get_engine
from lifeboard.main import create_app
from tests.clients import anon_client


def _issue(capsys: pytest.CaptureFixture[str], *args: str) -> str:
    cli.main(["issue-setup-token", *args])
    return capsys.readouterr().out.strip()


def test_issued_token_is_usable(tables: None, capsys: pytest.CaptureFixture[str]) -> None:
    token = _issue(capsys)
    assert len(token) >= 32
    with Session(get_engine()) as db:
        row = db.exec(select(CoreSetupToken)).one()
    assert row.token_hash == hash_token(token)
    assert row.used_at is None
    assert row.reset_passkeys is False
    remaining = row.expires_at - utcnow()
    assert timedelta(minutes=14) < remaining <= timedelta(minutes=15)

    client = anon_client(create_app())
    client.headers[CSRF_HEADER] = "1"
    response = client.post("/api/auth/register/begin", json={"setupToken": token})
    assert response.status_code == 200


def test_ttl_option(tables: None, capsys: pytest.CaptureFixture[str]) -> None:
    _issue(capsys, "--ttl-minutes", "2")
    with Session(get_engine()) as db:
        row = db.exec(select(CoreSetupToken)).one()
    assert row.expires_at - utcnow() <= timedelta(minutes=2)


def test_reset_passkeys_flag(tables: None, capsys: pytest.CaptureFixture[str]) -> None:
    token = _issue(capsys, "--reset-passkeys")
    with Session(get_engine()) as db:
        row = db.exec(select(CoreSetupToken)).one()
    assert row.token_hash == hash_token(token)
    assert row.reset_passkeys is True


def test_unmigrated_data_dir_is_refused_without_creating_the_db(
    data_dir, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["issue-setup-token"])
    assert exit_info.value.code != 0
    err = capsys.readouterr().err
    assert "make migrate" in err and "Traceback" not in err
    assert not (data_dir / "lifeboard.db").exists()


@pytest.mark.parametrize("minutes", ["10081", "99999999999"])
def test_ttl_over_a_week_is_refused(
    tables: None, capsys: pytest.CaptureFixture[str], minutes: str
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["issue-setup-token", "--ttl-minutes", minutes])
    assert exit_info.value.code == 2
    assert "at most 10080 (7 days)" in capsys.readouterr().err


def test_ttl_of_a_week_is_accepted(tables: None, capsys: pytest.CaptureFixture[str]) -> None:
    _issue(capsys, "--ttl-minutes", "10080")
    with Session(get_engine()) as db:
        row = db.exec(select(CoreSetupToken)).one()
    assert row.expires_at - utcnow() > timedelta(days=6, hours=23)
