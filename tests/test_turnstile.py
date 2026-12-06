import os
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException

from app import turnstile


class TurnstileTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {
            "CLOUDFLARE_LOGIN_SITEKEY": "site-key",
            "CLOUDFLARE_LOGIN_SECRET": "secret-key",
            "CLOUDFLARE_LOGIN_HOSTNAME": "admin.example.test",
        })
        self.environment.start()

    def tearDown(self):
        self.environment.stop()

    def test_action_and_hostname_are_verified(self):
        self.assertEqual(turnstile.site_key(), "site-key")
        for hostname, action, accepted in [
            ("admin.example.test", "login", True),
            ("other.example.test", "login", False),
            ("admin.example.test", "other", False),
        ]:
            response = httpx.Response(200, json={"success": True, "hostname": hostname, "action": action}, request=httpx.Request("POST", turnstile.SITEVERIFY_URL))
            with self.subTest(hostname=hostname, action=action), patch.object(turnstile.httpx, "post", return_value=response) as post:
                if accepted:
                    turnstile.verify("token")
                else:
                    with self.assertRaises(HTTPException) as exc:
                        turnstile.verify("token")
                    self.assertEqual(exc.exception.status_code, 400)
                self.assertEqual(post.call_args.kwargs["data"], {"secret": "secret-key", "response": "token"})

    def test_service_errors_fail_closed(self):
        response = httpx.Response(
            200, json={"success": False, "error-codes": ["invalid-input-secret"]},
            request=httpx.Request("POST", turnstile.SITEVERIFY_URL),
        )
        with patch.object(turnstile.httpx, "post", return_value=response):
            with self.assertRaises(HTTPException) as exc:
                turnstile.verify("token")
            self.assertEqual(exc.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
