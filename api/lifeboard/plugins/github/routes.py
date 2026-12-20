"""GitHub HTTP routes; mounted by the registry under /api/github."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlmodel import Session

from lifeboard.core.db import get_session
from lifeboard.core.settings import get_settings
from lifeboard.plugins.github.models import GithubOverview
from lifeboard.plugins.github.summary import overview

router = APIRouter()


@router.get("/overview", response_model=GithubOverview)
def get_overview(session: Annotated[Session, Depends(get_session)]) -> GithubOverview:
    """What the last refresh stored. Never asks GitHub."""
    return overview(session, get_settings())
