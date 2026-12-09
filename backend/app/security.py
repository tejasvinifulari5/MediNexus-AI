from __future__ import annotations

from dataclasses import dataclass
import hmac
import os
from typing import Literal

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


LocalOperatorIdentifier = Literal["operator-01", "supervisor-01"]
LocalOperatorRole = Literal["reviewer", "supervisor"]


@dataclass(frozen=True)
class LocalOperatorIdentity:
    operator_identifier: LocalOperatorIdentifier
    role: LocalOperatorRole


_BEARER_SCHEME = HTTPBearer(auto_error=False)
_MIN_TOKEN_LENGTH = 32


class LocalOperatorAuthConfigurationError(ValueError):
    pass


def _configured_operator_tokens() -> tuple[tuple[str, LocalOperatorIdentity], ...]:
    configured = (
        (
            os.environ.get("MEDINEXUS_OPERATOR_01_TOKEN", ""),
            LocalOperatorIdentity("operator-01", "reviewer"),
        ),
        (
            os.environ.get("MEDINEXUS_SUPERVISOR_01_TOKEN", ""),
            LocalOperatorIdentity("supervisor-01", "supervisor"),
        ),
    )
    tokens = tuple(entry[0] for entry in configured)
    if any(
        not token
        or not token.isascii()
        or len(token) < _MIN_TOKEN_LENGTH
        or any(character.isspace() for character in token)
        for token in tokens
    ):
        raise LocalOperatorAuthConfigurationError
    if tokens[0] == tokens[1]:
        raise LocalOperatorAuthConfigurationError
    return configured


def require_local_operator(
    credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER_SCHEME),
) -> LocalOperatorIdentity:
    try:
        configured = _configured_operator_tokens()
    except LocalOperatorAuthConfigurationError as error:
        raise HTTPException(
            status_code=503,
            detail="Local operator authentication is not configured securely.",
        ) from error

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="A valid bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    if not token.isascii():
        raise HTTPException(
            status_code=401,
            detail="A valid bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    for configured_token, identity in configured:
        if hmac.compare_digest(token, configured_token):
            return identity

    raise HTTPException(
        status_code=401,
        detail="A valid bearer token is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )
