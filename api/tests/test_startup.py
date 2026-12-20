import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel
from starlette.websockets import WebSocketDisconnect

from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE, hash_token
from lifeboard.core.auth_models import CoreSession, utcnow
from lifeboard.core.db import get_engine
from lifeboard.core.settings import (
    ConfigError,
    Settings,
    get_settings,
    redact_url,
    require_config,
    require_secrets,
)
from lifeboard.main import create_app
from tests.fakes import raw_routes_plugin

API_DIR = Path(__file__).resolve().parent.parent
GOOD = "abcdefghijklmnopqrstuvwxyz012345"  # 32 distinct characters


@pytest.mark.parametrize(
    ("secret", "token", "match"),
    [
        (None, GOOD + "m", "SESSION_SECRET"),
        ("", GOOD + "m", "SESSION_SECRET"),
        ("   " * 20, GOOD + "m", "SESSION_SECRET"),
        ("short", GOOD + "m", "SESSION_SECRET"),
        (GOOD + "s", None, "MCP_TOKEN"),
        (GOOD + "s", "", "MCP_TOKEN"),
        (GOOD + "s", "x" * 31, "MCP_TOKEN"),
        (GOOD, GOOD, "differ"),
        (GOOD, f"  {GOOD}\n", "differ"),
        ("a" * 32, GOOD + "m", "SESSION_SECRET"),
        (GOOD + "s", "ab" * 20, "MCP_TOKEN"),
        ("abcdefg" * 5, GOOD + "m", "SESSION_SECRET"),  # 7 distinct
        ("31415926535897932384626433832795", GOOD + "m", "SESSION_SECRET"),  # ~106 bits
        (" " * 10 + GOOD[:31] + " " * 10, GOOD + "m", "SESSION_SECRET"),
        (GOOD + "s", GOOD + "é", "MCP_TOKEN.*printable ASCII"),
        (GOOD + "é", GOOD + "m", "SESSION_SECRET.*printable ASCII"),
        (GOOD + " s", GOOD + "m", "SESSION_SECRET.*printable ASCII"),
        (GOOD + "s", GOOD + "\tm", "MCP_TOKEN.*printable ASCII"),
        (GOOD, GOOD + "m", "contain"),
        (GOOD + "-extra", GOOD, "contain"),
        ("xx" + GOOD + "yy", GOOD + "y", "contain"),
        (GOOD, GOOD.upper(), "differ"),
        (GOOD + "s", "Q" + GOOD.upper() + "S", "contain"),
    ],
)
def test_startup_refuses_bad_secrets(
    monkeypatch: pytest.MonkeyPatch, secret: str | None, token: str | None, match: str
) -> None:
    for name, value in (("SESSION_SECRET", secret), ("MCP_TOKEN", token)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match=match), TestClient(create_app()):
        pass


def test_error_says_how_to_generate() -> None:
    with pytest.raises(ConfigError, match=r"secrets\.token_urlsafe\(32\)"):
        require_secrets(Settings(session_secret="", mcp_token=GOOD))


def test_startup_succeeds_with_secrets(tables: None) -> None:
    with TestClient(create_app()) as client:
        assert client.get("/api/health").status_code == 200


def test_startup_refuses_an_unmigrated_data_dir(data_dir: Path) -> None:
    # Else register/begin is an anonymous 500 ("no such table").
    with (
        pytest.raises(ConfigError, match=r"not migrated.*make migrate"),
        TestClient(create_app()),
    ):
        pass
    assert not (data_dir / "lifeboard.db").exists()


def test_import_and_openapi_work_without_secrets() -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("SESSION_SECRET", "MCP_TOKEN")}
    code = "from lifeboard.main import app; assert '/api/health' in app.openapi()['paths']"
    subprocess.run([sys.executable, "-c", code], env=env, cwd=API_DIR, check=True)


# One accept and one refuse case per alphabet class, at its threshold.
@pytest.mark.parametrize(
    "secret",
    [
        "3" + "1415926535" * 3 + "89793238",  # digits: 39 * log2(10) ~ 130 bits
        "28a082a08ac6f1f2a2668a82f8f1fa2a",  # hex: 32 * 4 = 128 bits, 8 distinct
        "28A082A08AC6F1F2A2668A82F8F1FA2A",
        "xgtmxmnuprufeeficeympyrkrtpnmgdo",  # one-case letters: 16 distinct
        "zcXXs4sGGQcF99ueF99XccemMWWMMOxO",  # letters and digits: 16 distinct
        "-9Eo8_GG4__D52o5_CCgm-oC9-jlo4D8",  # with - or _: 16 distinct
        "dhHC=7md..G==hsH.qh4ksClkth7tn4G",  # other printable: 16 distinct
    ],
)
def test_strength_threshold_accepts(secret: str) -> None:
    require_secrets(Settings(session_secret=secret, mcp_token=GOOD))


@pytest.mark.parametrize(
    "secret",
    [
        "a" * 32,  # lowercase (~150 bits) but 1 distinct
        "ab" * 20,
        "x" * 31,
        "31415926535897932384626433832795",  # 32 digits ~ 106 bits
        "3" + "1415926535" * 3 + "8979323",  # 38 digits ~ 126 bits
        "4bb797bf55f94ffe99e497e577bfb557",  # hex: 7 distinct
        "nggbsmcbwithhmldltublstgpleceueb",  # one-case letters: 15 distinct
        "daPiiQaaIqSaqqWaddDgqwdIPUlaPSQv",  # letters and digits: 15 distinct
        "-Ezrzmzj_EvnnyneA-v-99m_fd_ry-jv",  # with - or _: 15 distinct
        "qtll@qvJpCqCanpxvtxxJCauprcrwCuw",  # other printable: 15 distinct
    ],
)
def test_strength_threshold_refuses(secret: str) -> None:
    with pytest.raises(ConfigError, match="SESSION_SECRET"):
        require_secrets(Settings(session_secret=secret, mcp_token=GOOD))


@pytest.mark.parametrize(
    "secret",
    [
        "abcdefgh" * 4,
        "ABCDabcd" * 4,
        "a" * 25 + "bcdefgh",
        "0123456789" * 4,
        "0123456789abcdef" * 2,
        "Password1!" * 4,
        "changeme-changeme-changeme-12345",
        "0123456789abcdefghijklmnopqrstuv" * 2,  # periodic despite 32 distinct
    ],
)
def test_patterned_secrets_are_refused(secret: str) -> None:
    with pytest.raises(ConfigError, match="SESSION_SECRET looks too weak"):
        require_secrets(Settings(session_secret=secret, mcp_token=GOOD + "m"))


def test_runtime_secrets_are_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", f"  {GOOD}s\n")
    monkeypatch.setenv("MCP_TOKEN", f"\t{GOOD}m ")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.session_secret == GOOD + "s"
    assert settings.mcp_token == GOOD + "m"
    assert Settings(session_secret=" x ", mcp_token=" y ").session_secret == "x"


@pytest.mark.parametrize(
    "public_url",
    [
        "https://user@host:8443",
        "https://user:hunter2@life.example",
        "https://user/hunter2@example.com",  # urlsplit would take "user" as the host
        "https://host/a@b",
    ],
)
def test_public_url_refuses_userinfo(public_url: str) -> None:
    with pytest.raises(ConfigError, match="userinfo") as e:
        require_config(Settings(public_url=public_url))
    assert "hunter2" not in str(e.value)


def test_printable_ascii_bounds_are_accepted() -> None:
    require_secrets(Settings(session_secret="!" + GOOD + "~", mcp_token=GOOD[::-1] + "m"))


@pytest.mark.parametrize(
    ("public_url", "origin", "rp_id"),
    [
        ("https://localhost:443", "https://localhost", "localhost"),
        ("HTTPS://LifeBoard.Example.COM", "https://lifeboard.example.com", "lifeboard.example.com"),
        ("https://xn--bcher-kva.example", "https://xn--bcher-kva.example", "xn--bcher-kva.example"),
        ("http://localhost", "http://localhost", "localhost"),
        ("https://life.example.com", "https://life.example.com", "life.example.com"),
        ("http://localhost:8300", "http://localhost:8300", "localhost"),
        ("  https://localhost  ", "https://localhost", "localhost"),
    ],
)
def test_public_url_is_normalised(public_url: str, origin: str, rp_id: str) -> None:
    settings = Settings(public_url=public_url)
    require_config(settings)
    assert settings.origin == origin
    assert settings.rp_id == rp_id


@pytest.mark.parametrize(
    "public_url",
    [
        "http://example.com",
        "localhost",
        "localhost:8300",
        "ftp://x",
        "https://",
        "",
        "https://host:99999",
        "https://bad..label",
        "https://straße.de",
        "https://faß.example",
        "https://b%C3%BCcher.example",
        "https://example.com%2F.evil.com",
        "https://example.com\\@evil.com",
        "https://example.com\\evil.com",
        "https://a@b@example.com",
        "https://exa mple.com",
        "https://exa\tmple.com",
        "https://example.com\n.evil.com",
        "https://10.0.0.5",
        "http://10.0.0.5",
        "https://[2001:db8::1]",
        "https://[::ffff:127.0.0.1]",
        "https://[fe80::1%25eth0]",
        "https://[v1.x]",  # IPvFuture: urlsplit accepts it, browsers do not
        "https://[vF.a:b]",
        "https://2130706433",
        "https://127.1",
        "https://0x7f.0.0.1",
        "https://0x7f000001",
        "https://127.0.0.0x1",
        "https://example.123",  # browsers read a numeric or hex last label as IPv4
        "https://example.0x1",
        "https://exa\x01mple.com",
        "https://exa\x7fmple.com",
        "https://example.com/\x00",
        "https://example.com/?a\x1fb",
        "https://lifeboard.example.com;8443",  # a typo for ':'
        "https://life{board.example",
        "https://life_board.example",
        "https://-lifeboard.example",
        "https://lifeboard-.example",
    ],
)
def test_bad_public_url_is_refused(public_url: str) -> None:
    with pytest.raises(ConfigError, match="PUBLIC_URL"):
        require_config(Settings(public_url=public_url))


@pytest.mark.parametrize(
    ("public_url", "parts"),
    [
        ("https://x.example/", "a path"),
        ("https://x.example/app", "a path"),
        ("https://x.example?q", "a query"),
        ("https://x.example#f", "a fragment"),
        ("https://x.example?", "a query"),
        ("https://x.example#", "a fragment"),
        ("https://x.example/?", r"a path \(even a trailing '/'\) and a query"),
        ("https://x.example:8443/some/path?q", "a path .* and a query"),
        ("https://x.example/#frag", "a path .* and a fragment"),
        ("https://x.example?q#f", "a query and a fragment"),
        ("HTTPS://LifeBoard.Example.COM:443/app", "a path"),
        ("http://localhost:8300/", "a path"),
    ],
)
def test_public_url_with_a_path_query_or_fragment_is_refused(public_url: str, parts: str) -> None:
    # Caddy uses PUBLIC_URL as its site address, where a path becomes a path matcher. The message
    # names the offending part, since the redacted URL it shows would itself be valid.
    with pytest.raises(
        ConfigError, match=rf"^PUBLIC_URL has {parts}[^;]*;.*Shown without them"
    ) as e:
        require_config(Settings(public_url=public_url))
    for secret in ("/app", "/some", "#frag", "?q", "#f"):
        assert secret not in str(e.value)


@pytest.mark.parametrize(
    "public_url",
    [
        "https://127.0.0.1",
        "https://127.0.0.1:8443",
        "http://127.0.0.1:80",
        "https://[::1]",
        "https://[::1]:8443",
        "http://[::1]:8300",
        "https://10.0.0.5",
    ],
)
def test_ip_public_url_is_refused_in_favour_of_localhost(public_url: str) -> None:
    # WebAuthn forbids an IP address as the rp id, loopback included.
    with pytest.raises(ConfigError, match=r"PUBLIC_URL.*IP address.*localhost"):
        require_config(Settings(public_url=public_url))


@pytest.mark.parametrize(
    "public_url",
    ["https://example.com.", "https://example.com.:8443", "http://localhost.", "https://a.b./x"],
)
def test_trailing_dot_host_is_refused(public_url: str) -> None:
    with pytest.raises(ConfigError, match=r"PUBLIC_URL.*trailing dot"):
        require_config(Settings(public_url=public_url))


@pytest.mark.parametrize("public_url", ["https://[zz]", "https://u:hunter2@[::1"])
def test_unparseable_public_url_is_a_config_error(public_url: str) -> None:
    with pytest.raises(ConfigError, match="PUBLIC_URL") as e:
        require_config(Settings(public_url=public_url))
    assert e.value.__suppress_context__
    assert "hunter2" not in str(e.value)


def test_unicode_host_must_be_given_as_punycode() -> None:
    with pytest.raises(ConfigError, match=r"xn--"):
        require_config(Settings(public_url="https://bücher.example"))


@pytest.mark.parametrize(
    "public_url",
    [
        "https://user:hunter2-pw@10.0.0.5",
        "http://user:hunter2-pw@example.com",
        "https://user:hunter2-pw@host:99999",
        "https://user:hunter2-pw@straße.de",
        "https://u:hunter@2pw@example.com",  # masked up to the last '@'
        "https://u:hunter2\n@example.com",  # even across a newline
    ],
)
def test_config_errors_redact_userinfo(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, public_url: str
) -> None:
    with pytest.raises(ConfigError) as e:
        require_config(Settings(public_url=public_url))
    assert "hunter" not in str(e.value) and "2pw" not in str(e.value)
    assert "://***@" in str(e.value)
    monkeypatch.setenv("PUBLIC_URL", public_url)
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    with caplog.at_level(logging.ERROR, logger="lifeboard.core.auth"):
        assert client.get("/api/health").status_code == 500
    assert "PUBLIC_URL" in caplog.text
    assert "hunter" not in caplog.text and "2pw" not in caplog.text


@pytest.mark.parametrize(
    "public_url",
    ["https://u:s3cr/et@example.com", "https://u:p?w@example.com", "https://u:p#w@example.com"],
)
def test_redact_url_masks_up_to_the_last_at(public_url: str) -> None:
    assert redact_url(public_url) == "https://***@example.com"


@pytest.mark.parametrize(
    ("public_url", "shown"),
    [
        ("https://example.com", "https://example.com"),
        ("https://example.com:8443/a/b?q=1#f", "https://example.com"),
        ("https://[::1]:8443", "https://[::1]"),
        ("localhost", "<PUBLIC_URL>"),
        ("https://[zz]", "<PUBLIC_URL>"),
        # A look-alike '@' anywhere, even in the path (urlsplit refuses it in the host).
        ("https://example.com/a﹫b", "<PUBLIC_URL>"),
    ],
)
def test_redact_url_shows_only_scheme_and_host(public_url: str, shown: str) -> None:
    assert redact_url(public_url) == shown


@pytest.mark.parametrize("separator", ["/", "?", "#"])
def test_userinfo_split_by_a_delimiter_is_never_shown(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, separator: str
) -> None:
    public_url = f"https://u:hunter2{separator}xyzzy@example.com"
    with pytest.raises(ConfigError) as e:
        require_config(Settings(public_url=public_url))
    assert "hunter2" not in str(e.value) and "xyzzy" not in str(e.value)
    monkeypatch.setenv("PUBLIC_URL", public_url)
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    with caplog.at_level(logging.ERROR, logger="lifeboard.core.auth"):
        assert client.get("/api/health").status_code == 500
    assert "PUBLIC_URL" in caplog.text
    assert "hunter2" not in caplog.text and "xyzzy" not in caplog.text


@pytest.mark.parametrize("at", ["%40", "\uff20", "\ufe6b"])  # encoded, fullwidth, small
def test_lookalike_at_sign_never_shows_the_password(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, at: str
) -> None:
    public_url = f"https://u:hunter2{at}example.com"
    with pytest.raises(ConfigError) as e:
        require_config(Settings(public_url=public_url))
    assert "hunt" not in str(e.value) and "ter2" not in str(e.value)
    monkeypatch.setenv("PUBLIC_URL", public_url)
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    with caplog.at_level(logging.ERROR, logger="lifeboard.core.auth"):
        assert client.get("/api/health").status_code == 500
    assert "PUBLIC_URL" in caplog.text
    assert "hunt" not in caplog.text and "ter2" not in caplog.text


@pytest.mark.parametrize(
    "public_url",
    [
        "https://ghp_TOKENhunter2:x%40host.example",  # urlsplit reads the userinfo as the host
        "https://ghp_TOKENhunter2:x%40HOST.example",
        "https://user:pw%40x@host",
        "https://ghp_TOKENhunter2:x＠host.example",
        "https://ghp_TOKENhunter2:x﹫host.example",
        "https://ghp_TOKENhunter2:notaport",
        "https://ghp_TOKENhunter2:١٢٣",  # Arabic-Indic digits
        "https://ghp_TOKENhunter2:１２３",  # fullwidth digits
    ],
)
def test_redact_url_never_shows_a_username_read_as_the_host(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, public_url: str
) -> None:
    assert redact_url(public_url) == "<PUBLIC_URL>"
    with pytest.raises(ConfigError) as e:
        require_config(Settings(public_url=public_url))
    monkeypatch.setenv("PUBLIC_URL", public_url)
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    with caplog.at_level(logging.ERROR, logger="lifeboard.core.auth"):
        assert client.get("/api/health").status_code == 500
    for text in (str(e.value), caplog.text):
        assert "PUBLIC_URL" in text
        assert not any(frag in text.lower() for frag in ("ghp_", "token", "hunter2", "user:", "pw"))


def test_startup_refuses_bad_public_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_URL", "localhost")
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="PUBLIC_URL"), TestClient(create_app()):
        pass


@pytest.mark.parametrize(
    ("secret", "token"),
    [
        (GOOD + "A", GOOD + "B"),
        ("A" + GOOD, "B" + GOOD),
        (GOOD[:17] + "-" * 11 + "XYZW", GOOD[:17] + "=" * 11 + "QRST"),  # 17 of 32 shared
        ("X" + GOOD[::-1], "y" + GOOD[::-1].upper()),
    ],
)
def test_near_duplicate_secrets_are_refused(secret: str, token: str) -> None:
    with pytest.raises(ConfigError, match="too similar"):
        require_secrets(Settings(session_secret=secret, mcp_token=token))


def test_secrets_differing_only_in_the_middle_are_refused() -> None:
    secret = GOOD[:10] + "ABCDEFGHIJKL" + GOOD[22:]
    token = GOOD[:10] + "MNOPQRSTUVWX" + GOOD[22:]  # 10 + 10 of 32 shared
    with pytest.raises(ConfigError, match="too similar"):
        require_secrets(Settings(session_secret=secret, mcp_token=token))


@pytest.mark.parametrize(
    ("secret", "token"),
    [
        ("!#$%&()*" + GOOD[8:25] + "+,-.:;<", "=>?[]^_{" + GOOD[8:25] + "|}~@ABC"),  # 17 of 32
        (GOOD[8:] + GOOD[:8], GOOD),  # rotated: 24 of 32 in one block
    ],
)
def test_secrets_sharing_a_long_block_are_refused(secret: str, token: str) -> None:
    with pytest.raises(ConfigError, match="too similar"):
        require_secrets(Settings(session_secret=secret, mcp_token=token))


def test_half_shared_block_is_accepted() -> None:
    secret = "!#$%&()*" + GOOD[8:24] + "+,-.:;<>"
    token = "=?[]^_{|" + GOOD[8:24] + "}~@ABCDE"  # 16 of 32
    require_secrets(Settings(session_secret=secret, mcp_token=token))


def test_half_shared_prefix_is_accepted() -> None:
    require_secrets(Settings(session_secret=GOOD[:16] + "ABCDEFGHIJKLMNOP", mcp_token=GOOD))


@pytest.mark.parametrize("which", ["session_secret", "mcp_token"])
def test_overlong_secrets_are_refused_quickly(which: str) -> None:
    long = {"session_secret": GOOD + "s", "mcp_token": GOOD + "m"}
    long[which] = secrets.token_urlsafe(75_000)  # 100k characters
    other = "mcp_token" if which == "session_secret" else "session_secret"
    long[other] = secrets.token_urlsafe(75_000)[:1024]
    start = time.perf_counter()
    with pytest.raises(ConfigError, match="at most 1024"):
        require_secrets(Settings(**long))
    assert time.perf_counter() - start < 1


def test_longest_secrets_are_accepted() -> None:
    a, b = secrets.token_urlsafe(768), secrets.token_urlsafe(768)  # 1024 characters each
    require_secrets(Settings(session_secret=a, mcp_token=b))


def _makefile_secret() -> str:
    # GEN_SECRET: head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=[:space:]'
    return base64.b64encode(os.urandom(32)).decode().translate(str.maketrans("+/", "-_", "="))


def _draw(generate: Callable[[], str]) -> str:
    # Startup refuses two kinds of short hex value on purpose, however random: digits only
    # (1 token_hex(16) in 3.4 million) and under 8 distinct characters (1 in 28 million).
    # 4000 draws a run hit one now and then, so draw again.
    while (value := generate()).isdigit() or len(set(value)) < 8:
        pass
    return value


@pytest.mark.parametrize("refused", ["31415926535897932384626433832795", "0123abc" * 4 + "cab3"])
def test_draw_skips_a_random_value_that_startup_refuses(refused: str) -> None:
    with pytest.raises(ConfigError, match="looks too weak"):
        require_secrets(Settings(session_secret=refused, mcp_token=secrets.token_urlsafe(32)))
    good = "9f86d081884c7d659a2feaa0c55ad015"
    assert _draw(iter([refused, good]).__next__) == good


@pytest.mark.parametrize(
    "generate",
    [
        lambda: secrets.token_hex(32),  # openssl rand -hex 32
        lambda: secrets.token_hex(16),
        lambda: uuid.uuid4().hex,
        lambda: secrets.token_urlsafe(32),
        lambda: base64.b64encode(os.urandom(32)).decode(),
        _makefile_secret,
    ],
)
def test_independent_random_secrets_are_accepted(generate: Callable[[], str]) -> None:
    for _ in range(2000):
        require_secrets(Settings(session_secret=_draw(generate), mcp_token=_draw(generate)))


def _micros_from_now() -> int:
    return (utcnow() + timedelta(minutes=5) - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(
        microseconds=1
    )


def _empty_key_mac(data: bytes) -> str:
    digest = hmac.new(b"", data, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def test_without_lifespan_empty_secrets_never_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    # e.g. uvicorn --lifespan off: the startup check never runs.
    monkeypatch.setenv("SESSION_SECRET", "")
    get_settings.cache_clear()
    SQLModel.metadata.create_all(get_engine())
    raw = "forged"
    with Session(get_engine()) as db:
        now = utcnow()
        db.add(
            CoreSession(
                token_hash=hash_token(raw),
                created_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(days=1),
            )
        )
        db.commit()
    # The flow key an empty SESSION_SECRET would give.
    flow_key = hmac.new(b"", b"lifeboard-flow-v1", hashlib.sha256).digest()
    payload = (
        base64.urlsafe_b64encode(
            json.dumps({"kind": "login", "challenge": "AA", "exp": _micros_from_now()}).encode()
        )
        .decode()
        .rstrip("=")
    )
    flow_mac = (
        base64.urlsafe_b64encode(hmac.new(flow_key, payload.encode(), hashlib.sha256).digest())
        .decode()
        .rstrip("=")
    )

    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    client.headers[CSRF_HEADER] = "1"
    client.cookies.set(SESSION_COOKIE, f"{raw}.{_empty_key_mac(raw.encode())}")
    responses = [
        client.get("/api/auth/me"),
        client.get("/api/plugins"),
        client.post("/api/auth/login/begin"),
        client.post(
            "/api/auth/login/finish",
            json={
                "flowId": f"{payload}.{flow_mac}",
                "credential": {
                    "id": "c",
                    "rawId": "c",
                    "type": "public-key",
                    "response": {"clientDataJSON": "", "authenticatorData": "", "signature": ""},
                },
            },
        ),
    ]
    assert [r.status_code for r in responses] == [500] * 4


@pytest.mark.parametrize("path", ["/", "/api/health"])
def test_without_lifespan_a_bad_public_url_never_serves(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    monkeypatch.setenv("PUBLIC_URL", "localhost")
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    assert client.get(path).status_code == 500


@pytest.mark.parametrize(
    ("name", "value"), [("SESSION_SECRET", ""), ("MCP_TOKEN", "short"), ("PUBLIC_URL", "localhost")]
)
def test_without_lifespan_websockets_close_on_bad_config(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    client = TestClient(create_app([raw_routes_plugin()]), base_url="https://testserver")
    with (
        pytest.raises(WebSocketDisconnect) as e,
        client.websocket_connect("/api/raw/ws", headers={"Origin": "https://localhost"}),
    ):
        pass
    assert e.value.code == 1011


def test_misconfiguration_is_logged_once_and_redacted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PUBLIC_URL", "https://user:hunter2-pw@10.0.0.5")
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    with caplog.at_level(logging.ERROR, logger="lifeboard.core.auth"):
        assert [client.get("/api/health").status_code for _ in range(3)] == [500] * 3
    records = [r for r in caplog.records if r.name == "lifeboard.core.auth"]
    assert len(records) == 1
    assert records[0].exc_info is not None
    assert "hunter2" not in caplog.text
    assert "https://***@10.0.0.5" in caplog.text
