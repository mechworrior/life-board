from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlmodel import Session

from lifeboard.core.db import get_engine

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
