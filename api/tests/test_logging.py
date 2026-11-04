import logging
from collections.abc import Iterator

import pytest

from lifeboard.core.log import FORMAT
from lifeboard.main import create_app


@pytest.fixture
def lifeboard_logger() -> Iterator[logging.Logger]:
    logger = logging.getLogger("lifeboard")
    saved = (logger.level, logger.handlers[:])
    logger.handlers.clear()
    logger.setLevel(logging.NOTSET)
    yield logger
    logger.setLevel(saved[0])
    logger.handlers[:] = saved[1]


def test_lifeboard_logger_configured_from_env(
    lifeboard_logger: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    uvicorn = [logging.getLogger(n) for n in ("uvicorn", "uvicorn.error", "uvicorn.access")]
    before = [(lg.level, lg.handlers[:], lg.propagate) for lg in uvicorn]
    monkeypatch.setenv("LOG_LEVEL", "debug")
    create_app([])
    create_app([])
    assert lifeboard_logger.level == logging.DEBUG
    assert len(lifeboard_logger.handlers) == 1
    assert lifeboard_logger.handlers[0].formatter._fmt == FORMAT
    assert [(lg.level, lg.handlers[:], lg.propagate) for lg in uvicorn] == before


def test_log_level_defaults_to_info(
    lifeboard_logger: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    create_app([])
    assert lifeboard_logger.level == logging.INFO


@pytest.mark.parametrize("value", ["bogus", "verbose", "10"])
def test_bad_log_level_fails_at_startup(
    lifeboard_logger: logging.Logger, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("LOG_LEVEL", value)
    with pytest.raises(ValueError, match=r"^LOG_LEVEL=.*DEBUG, INFO, WARNING, ERROR, CRITICAL"):
        create_app([])


def test_log_level_is_case_insensitive(
    lifeboard_logger: logging.Logger, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOG_LEVEL", "Warning")
    create_app([])
    assert lifeboard_logger.level == logging.WARNING


@pytest.mark.parametrize(("value", "level"), [(" info ", logging.INFO), ("  ", logging.INFO)])
def test_log_level_ignores_surrounding_whitespace(
    lifeboard_logger: logging.Logger, monkeypatch: pytest.MonkeyPatch, value: str, level: int
) -> None:
    monkeypatch.setenv("LOG_LEVEL", value)
    create_app([])
    assert lifeboard_logger.level == level
