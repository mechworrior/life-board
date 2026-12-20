import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, create_engine

from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings

if TYPE_CHECKING:
    from lifeboard.plugins.library.ndl import NdlClient

API_DIR = Path(__file__).resolve().parents[2]
NDL_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ndl"


@pytest.fixture
def library_session(data_dir: Path) -> Iterator[Session]:
    """A session on a fresh database migrated to head (DATA_DIR comes from tests/conftest.py)."""
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with Session(get_engine()) as session:
        yield session
    get_engine().dispose()


@pytest.fixture
def ndl_xml() -> Callable[[str], str]:
    """Return the raw fixture response for an ISBN-13."""
    return lambda isbn: (NDL_FIXTURES / f"isbn_{isbn}.xml").read_text(encoding="utf-8")


@pytest.fixture
def ndl_calls() -> list[str]:
    """ISBNs requested through clients built by make_ndl_client."""
    return []


@pytest.fixture
def make_ndl_client(ndl_calls: list[str]) -> Callable[..., "NdlClient"]:
    """Build an NdlClient on a MockTransport serving fixtures keyed by the isbn param."""

    def make(handler: Callable[[httpx.Request], httpx.Response] | None = None) -> "NdlClient":
        from lifeboard.plugins.library.ndl import NdlClient

        def serve(request: httpx.Request) -> httpx.Response:
            isbn = request.url.params["isbn"]
            ndl_calls.append(isbn)
            path = NDL_FIXTURES / f"isbn_{isbn}.xml"
            if not path.exists():
                return httpx.Response(404)
            return httpx.Response(200, text=path.read_text(encoding="utf-8"))

        return NdlClient(httpx.AsyncClient(transport=httpx.MockTransport(handler or serve)))

    return make


@contextmanager
def rival_after_read(table: str, rival: Callable[[Session], object], nth: int = 1):
    """Run `rival` on its own connection right after the main engine's nth SELECT from `table`.

    That is the worst moment for a read-then-write: the read is done, the write is not. If the
    write lock is already held the rival can't get in, so it runs once the block is over, as a
    waiting request would. Either way both writes happen, in a fixed order, without sleeping.
    """
    rival_engine = create_engine(get_settings().database_url, connect_args={"timeout": 0})
    seen = 0
    waiting = False

    def run() -> None:
        with Session(rival_engine) as session:
            rival(session)

    def after_execute(conn, cursor, statement, *_) -> None:
        nonlocal seen, waiting
        if not (statement.startswith("SELECT") and re.search(rf"FROM {table}\b", statement)):
            return
        seen += 1
        if seen == nth:
            try:
                run()
            except OperationalError as exc:
                if "locked" not in str(exc):
                    raise
                waiting = True

    engine = get_engine()
    event.listen(engine, "after_cursor_execute", after_execute)
    try:
        yield
    finally:
        event.remove(engine, "after_cursor_execute", after_execute)
    assert seen >= nth, f"SELECT number {nth} from {table} never ran"
    if waiting:
        run()
    rival_engine.dispose()
