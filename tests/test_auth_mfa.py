import os
import unittest
from unittest.mock import patch

import httpx
import jwt
import pyotp
from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.database import get_db
from app.models import AuthMfa, User
from app.routers import auth
from app.security import get_current_user, hash_password


class AuthMfaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.environment = patch.dict(os.environ, {
            "NODE_ENV": "production",
            "MFA_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        })
        self.environment.start()
        self.turnstile = patch.object(auth.turnstile, "verify").start()
        self.mail = patch.object(auth, "send_enrolment_code").start()
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        User.__table__.create(self.engine)
        AuthMfa.__table__.create(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add(User(
                id=1, login="alice", name="Alice", email="alice@example.test",
                password=hash_password("test-password"),
            ))
            db.commit()
        app = FastAPI()
        app.include_router(auth.router)

        def db_override():
            with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = db_override

        @app.get("/protected")
        def protected(user: User = Depends(get_current_user)):
            return {"id": user.id}

        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        self.engine.dispose()
        patch.stopall()

    async def start(self):
        response = await self.client.post(
            "/login", json={"login": "alice", "password": "test-password", "turnstile_token": "valid"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_enrolment_recovery_and_replay(self):
        legacy = jwt.encode({"id": 1}, get_settings().jwt_key, algorithm="HS256")
        self.assertEqual((await self.client.get("/protected", headers={"Authorization": f"Bearer {legacy}"})).status_code, 401)
        initial = await self.start()
        self.assertEqual(initial["stage"], "email")
        self.assertNotIn("cookie", initial)
        code = self.mail.call_args.args[1]
        email = await self.client.post("/auth/verify", json={"challenge": initial["challenge"], "code": code})
        self.assertEqual(email.status_code, 200, email.text)
        setup = email.json()
        self.assertEqual(setup["stage"], "setup")
        otp = pyotp.TOTP(setup["secret"]).now()
        verified = await self.client.post("/auth/verify", json={"challenge": initial["challenge"], "code": otp})
        self.assertEqual(verified.status_code, 200, verified.text)
        result = verified.json()
        self.assertEqual(len(result["backup_codes"]), 10)
        self.assertNotIn("password", result["data"])
        self.assertEqual((await self.client.get("/protected")).status_code, 200)
        self.assertEqual((await self.client.post("/auth/verify", json={"challenge": initial["challenge"], "code": otp})).status_code, 401)
        second = await self.start()
        self.assertEqual(second["stage"], "totp")
        self.assertEqual((await self.client.post("/auth/verify", json={"challenge": second["challenge"], "code": otp})).status_code, 400)
        backup = result["backup_codes"][0]
        self.assertEqual((await self.client.post("/auth/verify", json={"challenge": second["challenge"], "code": backup})).status_code, 200)
        third = await self.start()
        self.assertEqual((await self.client.post("/auth/verify", json={"challenge": third["challenge"], "code": backup})).status_code, 400)

    async def test_throttle_persists_on_failed_codes(self):
        initial = await self.start()
        code = self.mail.call_args.args[1]
        wrong = "1" * 8 if code != "1" * 8 else "2" * 8
        for _ in range(5):
            self.assertEqual((await self.client.post("/auth/verify", json={"challenge": initial["challenge"], "code": wrong})).status_code, 400)
        self.assertEqual((await self.client.post("/auth/verify", json={"challenge": initial["challenge"], "code": code})).status_code, 429)

    async def test_development_bypass_never_authenticates_in_production(self):
        os.environ["NODE_ENV"] = "development"
        result = await self.start()
        token = result["cookie"].split(";")[0].removeprefix("Authorization=")
        self.assertTrue(jwt.decode(token, get_settings().jwt_key, algorithms=["HS256"])["development_login"])
        self.assertEqual((await self.client.get("/protected")).status_code, 200)
        self.mail.assert_not_called()
        os.environ["NODE_ENV"] = "production"
        self.assertEqual((await self.client.get("/protected")).status_code, 401)

    async def test_invalid_turnstile_stops_login(self):
        from fastapi import HTTPException

        self.turnstile.side_effect = HTTPException(status_code=400, detail="Invalid challenge")
        response = await self.client.post(
            "/login", json={"login": "alice", "password": "test-password", "turnstile_token": "invalid"},
        )
        self.assertEqual(response.status_code, 400)
        self.mail.assert_not_called()

    async def test_production_rejects_weak_signing_secret(self):
        with patch.dict(os.environ, {"NODE_ENV": "production", "SECRET_KEY": "Keller Organisator"}):
            with self.assertRaises(RuntimeError):
                Settings()


if __name__ == "__main__":
    unittest.main()
