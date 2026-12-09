import os
import sys
import tempfile
import unittest

from pathlib import Path
from datetime import datetime, timedelta, timezone

TEMP_DIR = tempfile.TemporaryDirectory()

os.environ["STUDENT_ID"] = "202401648"
os.environ["MQTT_USER"] = "bridge"
os.environ["MQTT_PW"] = "test-password"
os.environ["VIEWER_PW"] = "test-viewer"
os.environ["MANAGER_PW"] = "test-manager"
os.environ["DATA_DIR"] = TEMP_DIR.name

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app")
)

import jwt

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from config import JWT_SECRET, JWT_ALGORITHM

from auth import (
    authenticate_user,
    create_access_token,
    decode_access_token,
    get_current_user,
    require_manager,
    get_sse_user,
)


class AuthTests(unittest.TestCase):

    def assert_http_error(self, status, func, *args):
        with self.assertRaises(HTTPException) as ctx:
            func(*args)

        self.assertEqual(
            ctx.exception.status_code,
            status,
        )

    def payload(self, username="viewer", role="viewer"):
        now = datetime.now(timezone.utc)

        return {
            "sub": username,
            "role": role,
            "iat": now,
            "exp": now + timedelta(hours=1),
        }

    def sign(self, payload):
        return jwt.encode(
            payload,
            JWT_SECRET,
            algorithm=JWT_ALGORITHM,
        )

    def test_01_viewer_login(self):
        self.assertEqual(
            authenticate_user(
                "viewer", "test-viewer"
            ),
            "viewer",
        )

    def test_02_manager_login(self):
        self.assertEqual(
            authenticate_user(
                "manager", "test-manager"
            ),
            "manager",
        )

    def test_03_wrong_password(self):
        self.assertIsNone(
            authenticate_user(
                "viewer", "wrong-password"
            )
        )

    def test_04_unknown_user(self):
        self.assertIsNone(
            authenticate_user(
                "unknown", "test-viewer"
            )
        )

    def test_05_viewer_token(self):
        token = create_access_token(
            "viewer", "viewer"
        )

        user = decode_access_token(token)

        self.assertEqual(user["username"], "viewer")
        self.assertEqual(user["role"], "viewer")

    def test_06_manager_token(self):
        token = create_access_token(
            "manager", "manager"
        )

        user = decode_access_token(token)

        self.assertEqual(user["username"], "manager")
        self.assertEqual(user["role"], "manager")

    def test_07_expired_token(self):
        payload = self.payload()

        now = datetime.now(timezone.utc)

        payload["iat"] = now - timedelta(hours=2)
        payload["exp"] = now - timedelta(hours=1)

        token = self.sign(payload)

        self.assert_http_error(
            401, decode_access_token, token
        )

    def test_08_forged_token(self):
        token = jwt.encode(
            self.payload(),
            "wrong-signing-secret",
            algorithm=JWT_ALGORITHM,
        )

        self.assert_http_error(
            401, decode_access_token, token
        )

    def test_09_invalid_token_format(self):
        self.assert_http_error(
            401,
            decode_access_token,
            "not-a-valid-jwt",
        )

    def test_10_missing_required_claim(self):
        payload = self.payload()

        del payload["exp"]

        token = self.sign(payload)

        self.assert_http_error(
            401, decode_access_token, token
        )

    def test_11_invalid_role(self):
        token = self.sign(
            self.payload("admin", "admin")
        )

        self.assert_http_error(
            401, decode_access_token, token
        )

    def test_12_missing_bearer_token(self):
        self.assert_http_error(
            401, get_current_user, None
        )

    def test_13_valid_bearer_token(self):
        token = create_access_token(
            "viewer", "viewer"
        )

        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials=token,
        )

        user = get_current_user(credentials)

        self.assertEqual(user["role"], "viewer")

    def test_14_viewer_forbidden(self):
        user = {
            "username": "viewer",
            "role": "viewer",
        }

        self.assert_http_error(
            403, require_manager, user
        )

    def test_15_manager_allowed(self):
        user = {
            "username": "manager",
            "role": "manager",
        }

        self.assertEqual(
            require_manager(user),
            user,
        )

    def test_16_valid_sse_token(self):
        token = create_access_token(
            "viewer", "viewer"
        )

        user = get_sse_user(token)

        self.assertEqual(user["role"], "viewer")

    def test_17_missing_sse_token(self):
        self.assert_http_error(
            401, get_sse_user, None
        )

    def test_18_invalid_sse_token(self):
        self.assert_http_error(
            401, get_sse_user, "invalid-token"
        )

    def test_19_username_role_mismatch(self):
        token = self.sign(
            self.payload("viewer", "manager")
        )

        self.assert_http_error(
            401, decode_access_token, token
        )

        with self.assertRaises(ValueError):
            create_access_token(
                "viewer", "manager"
            )

    def test_20_invalid_algorithm(self):
        token = jwt.encode(
            self.payload(),
            JWT_SECRET,
            algorithm="HS512",
        )

        self.assert_http_error(
            401, decode_access_token, token
        )


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        TEMP_DIR.cleanup()
