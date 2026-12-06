import unittest
from datetime import datetime, timedelta, timezone

import httpx
import jwt

from app.config import get_settings
from app.database import get_db
from app.main import app
from app.models import User
from app.security import create_token


class FakeSession:
    def __init__(self):
        self.user = User(id=1, login="alice", password="hash", name="Alice", email="alice@example.test",
                         is_active=True, token_version=0)

    def get(self, model, user_id):
        return self.user if model is User and user_id == self.user.id else None


class RefreshTokenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app.dependency_overrides[get_db] = lambda: FakeSession()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.clear()

    async def test_user_id_without_token_cannot_refresh(self):
        response = await self.client.post("/refreshToken", json={"id": 1})
        self.assertIn(response.status_code, (401, 404))
        self.assertNotIn("cookie", response.json())

    async def test_refresh_uses_authenticated_user_not_request_id(self):
        response = await self.client.post(
            "/refreshToken",
            json={"id": 2},
            headers={"Authorization": f"Bearer {create_token(1)}"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["id"], 1)

    async def test_invalid_token_cannot_refresh(self):
        response = await self.client.post(
            "/refreshToken",
            json={"id": 1},
            headers={"Authorization": "Bearer invalid"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("cookie", response.json())

    async def test_expired_token_cannot_refresh(self):
        token = jwt.encode(
            {"id": 1, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
            get_settings().jwt_key,
            algorithm="HS256",
        )
        response = await self.client.post("/refreshToken", json={"id": 1}, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 401)

    async def test_valid_cookie_can_refresh(self):
        self.client.cookies.set("Authorization", create_token(1))
        response = await self.client.post("/refreshToken", json={"id": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["id"], 1)


if __name__ == "__main__":
    unittest.main()
