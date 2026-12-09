import secrets
from datetime import datetime, timedelta, timezone

import jwt

from fastapi import Depends, HTTPException, Query
from fastapi.security import (
    HTTPBearer,
    HTTPAuthorizationCredentials,
)

from config import (
    VIEWER_PW,
    MANAGER_PW,
    JWT_SECRET,
    JWT_ALGORITHM,
    JWT_EXPIRE_SECONDS,
)


bearer_scheme = HTTPBearer(auto_error=False)

VALID_ROLES = {"viewer", "manager"}


def unauthorized():
    return HTTPException(
        status_code=401,
        detail="Invalid or missing credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def authenticate_user(username, password):
    """Validate credentials and return the user's role."""

    if not isinstance(username, str):
        return None

    if not isinstance(password, str):
        return None

    accounts = {
        "viewer": VIEWER_PW,
        "manager": MANAGER_PW,
    }

    expected = accounts.get(username)

    if expected is None:
        return None

    if not secrets.compare_digest(
        password.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        return None

    return username


def create_access_token(username, role):
    """Create a signed JWT access token."""

    if role not in VALID_ROLES or username != role:
        raise ValueError("Invalid user or role")

    now = datetime.now(timezone.utc)

    payload = {
        "sub": username,
        "role": role,
        "iat": now,
        "exp": now + timedelta(
            seconds=JWT_EXPIRE_SECONDS
        ),
    }

    return jwt.encode(
        payload,
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )


def decode_access_token(token):
    """Validate signature, expiration and role."""

    if not isinstance(token, str) or not token:
        raise unauthorized()

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            options={
                "require": [
                    "sub",
                    "role",
                    "iat",
                    "exp",
                ]
            },
        )

    except jwt.InvalidTokenError:
        raise unauthorized()

    username = payload.get("sub")
    role = payload.get("role")

    if not isinstance(role, str):
        raise unauthorized()

    if role not in VALID_ROLES:
        raise unauthorized()

    if username != role:
        raise unauthorized()

    return {
        "username": username,
        "role": role,
    }


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(
        bearer_scheme
    ),
):
    """Authenticate normal REST API requests."""

    if credentials is None:
        raise unauthorized()

    if credentials.scheme.lower() != "bearer":
        raise unauthorized()

    return decode_access_token(
        credentials.credentials
    )


def require_manager(
    user: dict = Depends(get_current_user),
):
    """Allow only managers to control devices."""

    if user["role"] != "manager":
        raise HTTPException(
            status_code=403,
            detail="Manager permission required",
        )

    return user


def get_sse_user(
    token: str | None = Query(default=None),
):
    """Authenticate SSE using a query parameter."""

    if not token:
        raise unauthorized()

    return decode_access_token(token)
