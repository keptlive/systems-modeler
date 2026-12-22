"""Shared data on the server changes only with the operator's token."""
import hmac
import os

from fastapi import Header, HTTPException

TOKEN_VARIABLE = "SYSTEMS_MODELER_WRITE_TOKEN"
MIN_TOKEN_LENGTH = 32


def require_operator(authorization: str = Header(default="")):
    """Refuse the request unless it carries the configured bearer token.

    With no token configured, or one too short to be safe, every write is refused.
    """
    expected = os.environ.get(TOKEN_VARIABLE, "").strip()
    if len(expected) < MIN_TOKEN_LENGTH:
        raise HTTPException(status_code=403, detail="Changes to server data are turned off")
    scheme, _, given = authorization.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Changes to server data need the operator's token",
                            headers={"WWW-Authenticate": "Bearer"})
