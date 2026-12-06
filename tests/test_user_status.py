import os
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import mfa
from app.database import get_db
from app.models import AuthMfa, Placetype, User
from app.routers import auth, users
from app.security import create_token, hash_password


class UserStatusTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.environment = patch.dict(os.environ, {"NODE_ENV": "development", "APP_ENV": "development"})
        self.environment.start()
        self.turnstile = patch.object(auth.turnstile, "verify").start()
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        for table in (User.__table__, AuthMfa.__table__, Placetype.__table__):
            table.create(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.challenge = "a" * 43
        with self.sessions() as db:
            db.add_all([
                User(id=1, login="alice", password=hash_password("password"), name="Alice", email="alice@example.test"),
                User(id=2, login="bob", password=hash_password("password"), name="Bob", email="bob@example.test"),
            ])
            db.flush()
            db.add_all([
                Placetype(id=1, name="Test", userid=2),
                AuthMfa(user_id=2, challenge_hash=mfa.digest(self.challenge), backup_hashes=[], failed_attempts=0),
            ])
            db.commit()
        app = FastAPI()
        app.include_router(auth.router)
        app.include_router(users.router)

        def db_override():
            with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = db_override
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.alice_headers = {"Authorization": f"Bearer {create_token(1)}"}
        self.bob_headers = {"Authorization": f"Bearer {create_token(2)}"}

    async def asyncTearDown(self):
        await self.client.aclose()
        self.engine.dispose()
        patch.stopall()

    async def test_self_deactivation_and_unauthenticated_changes_are_rejected(self):
        response = await self.client.put("/users/1/status", json={"is_active": False}, headers=self.alice_headers)
        self.assertEqual(response.status_code, 403)
        response = await self.client.put("/users/2/status", json={"is_active": False})
        self.assertIn(response.status_code, (401, 404))
        response = await self.client.put("/users/999/status", json={"is_active": False}, headers=self.alice_headers)
        self.assertEqual(response.status_code, 404)

    async def test_deactivation_revokes_authentication_and_preserves_data(self):
        response = await self.client.put("/users/2/status", json={"is_active": False}, headers=self.alice_headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"], {"id": 2, "is_active": False})
        with self.sessions() as db:
            self.assertFalse(db.get(User, 2).is_active)
            self.assertEqual(db.get(Placetype, 1).userid, 2)
            self.assertIsNone(db.get(AuthMfa, 2).challenge_hash)

        self.assertEqual((await self.client.get("/users", headers=self.bob_headers)).status_code, 401)
        self.assertEqual((await self.client.post("/refreshToken", headers=self.bob_headers)).status_code, 401)
        response = await self.client.post("/login", json={
            "login": "bob", "password": "password", "turnstile_token": "valid",
        })
        self.assertEqual(response.status_code, 401)
        response = await self.client.post("/auth/verify", json={"challenge": self.challenge, "code": "123456"})
        self.assertEqual(response.status_code, 401)

        response = await self.client.put("/users/2/status", json={"is_active": True}, headers=self.alice_headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.client.get("/users", headers=self.bob_headers)).status_code, 401)
        response = await self.client.post("/login", json={
            "login": "bob", "password": "password", "turnstile_token": "valid",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.client.get("/users")).status_code, 200)
        self.assertEqual((await self.client.post(
            "/auth/verify", json={"challenge": self.challenge, "code": "123456"},
        )).status_code, 401)


if __name__ == "__main__":
    unittest.main()
