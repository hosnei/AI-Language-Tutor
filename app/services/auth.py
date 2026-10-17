"""Accounts: email + password, cookie sessions.

- Passwords are hashed with Argon2id (argon2-cffi defaults, RFC 9106 profile), in a
  worker thread so hashing never blocks the event loop.
- A login creates a random token. The browser keeps it in an HttpOnly cookie; the
  database only stores its SHA-256, so a leaked database cannot be replayed as logins.
- Signing up claims the browser's anonymous learner id: the account id IS that id,
  so the journey started before signing up stays attached without moving any data.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
import uuid
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError, ConflictError, InvalidCredentialsError
from app.db.repositories import UserRepository
from app.db.tables import AuthSessionRow, UserRow

COOKIE_NAME = "sp_session"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_BAD_LOGIN = "E-mail ou mot de passe incorrect."


def normalize_email(email: str) -> str:
    return email.strip().lower()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AuthService:
    def __init__(self, *, settings: Settings, users: UserRepository) -> None:
        self.settings = settings
        self.users = users
        self._hasher = PasswordHasher()
        self._dummy_hash: str | None = None

    async def signup(
        self, *, email: str, password: str, display_name: str, claim_id: str | None
    ) -> tuple[UserRow, str]:
        email = normalize_email(email)
        if len(email) > 254 or not _EMAIL.match(email):
            raise AppError("Adresse e-mail invalide.")
        if not 8 <= len(password) <= 256:
            raise AppError("Le mot de passe doit contenir au moins 8 caractères.")
        if await self.users.get_by_email(email) is not None:
            raise ConflictError("Cet e-mail a déjà un compte. Connecte-toi.")

        # Keep the anonymous journey of this browser, unless that id already has an owner.
        user_id = claim_id if claim_id and await self.users.get(claim_id) is None else None
        password_hash = await asyncio.to_thread(self._hasher.hash, password)
        user = await self.users.create(
            UserRow(
                id=user_id or str(uuid.uuid4()),
                email=email,
                password_hash=password_hash,
                display_name=display_name.strip()[:80],
            )
        )
        return user, await self._new_session(user.id)

    async def login(self, *, email: str, password: str) -> tuple[UserRow, str]:
        user = await self.users.get_by_email(normalize_email(email))
        if user is None:
            # Same work as a real check, so response time does not reveal which emails exist.
            await asyncio.to_thread(self._verify_dummy, password)
            raise InvalidCredentialsError(_BAD_LOGIN)
        try:
            await asyncio.to_thread(self._hasher.verify, user.password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError) as exc:
            raise InvalidCredentialsError(_BAD_LOGIN) from exc
        if self._hasher.check_needs_rehash(user.password_hash):
            new_hash = await asyncio.to_thread(self._hasher.hash, password)
            await self.users.set_password_hash(user.id, new_hash)
        return user, await self._new_session(user.id)

    async def logout(self, token: str) -> None:
        await self.users.delete_session(token_hash(token))

    async def user_for_token(self, token: str) -> UserRow | None:
        if not token or len(token) > 128:
            return None
        return await self.users.user_for_token(token_hash(token), utcnow())

    async def is_registered(self, learner_id: str) -> bool:
        return await self.users.get(learner_id) is not None

    async def _new_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        now = utcnow()
        await self.users.add_session(
            AuthSessionRow(
                token_hash=token_hash(token),
                user_id=user_id,
                created_at=now,
                expires_at=now + timedelta(days=self.settings.session_days),
            )
        )
        await self.users.purge_expired_sessions(now)
        return token

    def _verify_dummy(self, password: str) -> None:
        if self._dummy_hash is None:
            self._dummy_hash = self._hasher.hash(secrets.token_hex(16))
        try:
            self._hasher.verify(self._dummy_hash, password)
        except VerificationError:
            pass
