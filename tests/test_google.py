from dataclasses import replace
from time import time
from unittest import TestCase
from unittest.mock import patch

import jwt

from src.config import settings
from src.service.authentication import google
from src.service.authentication.errors import GoogleSignInError


class GoogleTokenTests(TestCase):
    def setUp(self):
        patcher = patch.object(google, "settings", replace(settings, google_client_id="client"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def read(self, **changes):
        claims = {
            "sub": "123",
            "iss": "https://accounts.google.com",
            "aud": "client",
            "exp": time() + 60,
            "email": "a@example.com",
            "email_verified": True,
        }
        return google.read_id_token(jwt.encode(claims | changes, "x" * 32, algorithm="HS256"))

    def test_accepts_valid_claims(self):
        self.assertEqual(self.read(), google.GoogleIdentity("123", "a@example.com"))

    def test_rejects_wrong_audience_issuer_and_expiry(self):
        for changes in ({"aud": "other"}, {"iss": "https://evil.example"}, {"exp": 1}):
            with self.subTest(changes), self.assertRaises(jwt.InvalidTokenError):
                self.read(**changes)

    def test_rejects_unverified_email(self):
        with self.assertRaises(GoogleSignInError):
            self.read(email_verified=False)
