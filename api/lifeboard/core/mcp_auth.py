"""Bearer-token check for the MCP endpoint. Separate from browser sessions: cookies never count."""

import hmac
from typing import Annotated

from fastapi import Depends, Header, HTTPException

from lifeboard.core.settings import Settings, get_settings


def require_mcp_token(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    # Exactly "Bearer <token>": padding around the token is rejected, not stripped.
    scheme, _, token = (authorization or "").partition(" ")
    expected = settings.mcp_token.encode()
    if not (
        scheme.lower() == "bearer" and expected and hmac.compare_digest(token.encode(), expected)
    ):
        raise HTTPException(
            status_code=401, detail="Not authenticated", headers={"WWW-Authenticate": "Bearer"}
        )
