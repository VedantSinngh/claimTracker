"""
tests/integration/test_signup_policy.py
────────────────────────────────────────
P0 security fix: with ALLOW_PRIVILEGED_SIGNUP off (production), the public
/auth/register endpoint must not hand out reviewer/admin roles. Privileged
accounts come from the BOOTSTRAP_* settings instead.
"""
from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthorizationError
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.services import auth_service as auth_module
from app.services.auth_service import AuthService

pytestmark = pytest.mark.asyncio


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def _payload(role: str) -> dict:
    return {"email": _email(), "password": "SecurePass1", "full_name": "Policy Test", "role": role}


@pytest.fixture
def locked_down(monkeypatch):
    monkeypatch.setattr(auth_module.settings, "ALLOW_PRIVILEGED_SIGNUP", False)


@pytest.mark.parametrize("role", ["admin", "reviewer"])
async def test_privileged_self_signup_is_forbidden(client: AsyncClient, roles, locked_down, role):
    r = await client.post("/auth/register", json=_payload(role))
    assert r.status_code == 403
    assert "disabled" in r.json()["detail"]


async def test_plain_user_signup_still_works(client: AsyncClient, roles, locked_down):
    r = await client.post("/auth/register", json=_payload("user"))
    assert r.status_code == 201
    assert r.json()["role"] == "user"


async def test_signup_options_reflect_the_policy(client: AsyncClient, roles, monkeypatch):
    r = await client.get("/auth/signup-options")
    assert r.json() == {"roles": ["user", "reviewer", "admin"]}

    monkeypatch.setattr(auth_module.settings, "ALLOW_PRIVILEGED_SIGNUP", False)
    r = await client.get("/auth/signup-options")
    assert r.json() == {"roles": ["user"]}


async def test_service_refuses_untrusted_admin(db_session: AsyncSession, roles, locked_down):
    request = RegisterRequest(
        email=_email(), password="SecurePass1", full_name="Nope", role="admin"
    )
    with pytest.raises(AuthorizationError):
        await AuthService(db_session).register(request)


async def test_bootstrap_creates_accounts_once(db_session: AsyncSession, roles, locked_down, monkeypatch):
    s = auth_module.settings
    admin_email, reviewer_email = _email(), _email()
    monkeypatch.setattr(s, "BOOTSTRAP_ADMIN_EMAIL", admin_email)
    monkeypatch.setattr(s, "BOOTSTRAP_ADMIN_PASSWORD", "AdminPass1")
    monkeypatch.setattr(s, "BOOTSTRAP_REVIEWER_EMAIL", reviewer_email)
    monkeypatch.setattr(s, "BOOTSTRAP_REVIEWER_PASSWORD", "ReviewPass1")

    svc = AuthService(db_session)
    assert await svc.bootstrap_accounts() == ["admin", "reviewer"]
    assert await svc.bootstrap_accounts() == []  # idempotent across reboots

    users = {
        u.email: u.role
        for u in (await db_session.execute(select(User))).scalars().all()
    }
    assert users[admin_email] == "admin"
    assert users[reviewer_email] == "reviewer"


async def test_bootstrap_skips_account_without_password(db_session: AsyncSession, roles, monkeypatch):
    s = auth_module.settings
    monkeypatch.setattr(s, "BOOTSTRAP_ADMIN_EMAIL", _email())
    monkeypatch.setattr(s, "BOOTSTRAP_ADMIN_PASSWORD", "")
    assert await AuthService(db_session).bootstrap_accounts() == []
