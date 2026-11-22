"""Login, tokens, refresh, passwords and user management, against a real Postgres.

Many tests here are ATTACKS: forged, expired or reused tokens, guessing
passwords, and an admin trying to lock everyone out.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from commercelake.api.deps import db_engine
from commercelake.api.main import app
from commercelake.cli import main as cli
from commercelake.core import auth
from commercelake.core.config import get_api_settings
from commercelake.core.models import AuditLog, RefreshToken, User


@pytest.fixture
def client(db, authkit):
    app.dependency_overrides[db_engine] = lambda: db
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings()
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def h(client, db, authkit):
    return authkit.Headers(client, db)


def login_raw(client, email, password):
    return client.post("/auth/login", json={"email": email, "password": password})


def actions(db) -> list[str]:
    with Session(db) as s:
        return list(s.scalars(select(AuditLog.action).order_by(AuditLog.id)))


def user_id(db, email) -> int:
    with Session(db) as s:
        return s.scalar(select(User.id).where(User.email == email))


def secret(authkit) -> str:
    return authkit.settings().jwt_secret.get_secret_value()


# ------------------------------------------------------------------ login
def test_login_returns_a_token_and_a_safe_cookie(client, db, authkit):
    authkit.make_user(db, "viewer")
    response = login_raw(client, "Viewer@Example.com ", authkit.PASSWORD)   # case + spaces ok
    assert response.status_code == 200
    body = response.json()
    assert body["expires_in"] == 900 and body["user"]["role"] == "viewer"
    cookie = response.headers["set-cookie"].lower()
    for part in ("cl_refresh=", "httponly", "samesite=strict", "path=/auth"):
        assert part in cookie
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.json()["email"] == "viewer@example.com"
    assert "password_hash" not in me.text


def test_wrong_password_and_unknown_email_look_the_same(client, db, authkit):
    authkit.make_user(db, "viewer")
    wrong = login_raw(client, "viewer@example.com", "wrong-password-123")
    unknown = login_raw(client, "nobody@example.com", "wrong-password-123")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_five_wrong_passwords_lock_the_account(client, db, authkit):
    authkit.make_user(db, "viewer")
    for _ in range(5):
        login_raw(client, "viewer@example.com", "wrong-password-123")
    # Locked: even the RIGHT password fails now, with the same message.
    assert login_raw(client, "viewer@example.com", authkit.PASSWORD).status_code == 401
    assert "user.locked" in actions(db)

    with db.begin() as conn:   # 15 minutes later...
        conn.exec_driver_sql("update meta.users set locked_until = now() - interval '1 second'")
    assert login_raw(client, "viewer@example.com", authkit.PASSWORD).status_code == 200


def test_password_is_stored_only_as_an_argon2_hash(db, authkit):
    authkit.make_user(db, "viewer")
    with Session(db) as s:
        stored = s.scalar(select(User.password_hash))
    assert stored.startswith("$argon2id$") and authkit.PASSWORD not in stored


# ------------------------------------------------------------------ forged tokens
def forge(authkit, user_id, key=None, **changes):
    t = datetime.now(UTC)
    claims = {"sub": str(user_id), "ver": 0, "typ": "access", "iss": "commercelake",
              "iat": t, "exp": t + timedelta(minutes=15)} | changes
    return jwt.encode(claims, key or secret(authkit), algorithm="HS256")


def test_a_correct_token_works(client, db, authkit):
    uid = authkit.make_user(db, "viewer").id
    good = forge(authkit, uid)
    assert client.get("/runs", headers={"Authorization": f"Bearer {good}"}).status_code == 200


@pytest.mark.parametrize("change", [
    {"exp": datetime.now(UTC) - timedelta(seconds=1)},        # expired
    {"typ": "refresh"},                                        # not an access token
    {"iss": "someone-else"},                                   # wrong issuer
    {"ver": 99},                                               # old token version
    {"sub": "999999"},                                         # no such user
    {"key": "another-secret-another-secret-another-secret"},   # wrong signing key
])
def test_forged_or_stale_tokens_are_refused(client, db, authkit, change):
    uid = authkit.make_user(db, "viewer").id
    token = forge(authkit, uid, **change)
    assert client.get("/runs", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_unsigned_alg_none_token_is_refused(client, db, authkit):
    uid = authkit.make_user(db, "admin").id
    token = jwt.encode({"sub": str(uid), "ver": 0, "typ": "access", "iss": "commercelake",
                        "iat": 1, "exp": 4_000_000_000}, None, algorithm="none")
    assert client.get("/users", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_the_role_inside_a_token_is_never_trusted(client, db, authkit):
    """Even a validly signed token that says role=admin gives only the DB role."""
    uid = authkit.make_user(db, "viewer").id
    token = forge(authkit, uid, role="admin")
    assert client.get("/users", headers={"Authorization": f"Bearer {token}"}).status_code == 403


# ------------------------------------------------------------------ changes work at once
def test_role_change_works_on_the_next_request(client, db, h):
    assert client.post("/transform", headers=h.viewer).status_code == 403
    vid = user_id(db, "viewer@example.com")
    assert client.patch(f"/users/{vid}", json={"role": "operator"},
                        headers=h.admin).status_code == 200
    assert client.post("/transform", headers=h.viewer).status_code == 202   # same token
    assert "user.role_changed" in actions(db)


def test_deactivation_ends_access_at_once(client, db, h):
    vid = user_id(db, "viewer@example.com")
    client.patch(f"/users/{vid}", json={"is_active": False}, headers=h.admin)
    assert client.get("/runs", headers=h.viewer).status_code == 401
    assert login_raw(client, "viewer@example.com", "Correct-Horse-Battery-9").status_code == 401
    with Session(db) as s:   # its refresh tokens are revoked too
        assert all(t.revoked_at for t in s.scalars(
            select(RefreshToken).where(RefreshToken.user_id == vid)))
    client.patch(f"/users/{vid}", json={"is_active": True}, headers=h.admin)
    assert login_raw(client, "viewer@example.com", "Correct-Horse-Battery-9").status_code == 200


# ------------------------------------------------------------------ refresh tokens
def test_refresh_rotates_and_a_reused_token_ends_the_login(client, db, authkit):
    authkit.make_user(db, "viewer")
    login_raw(client, "viewer@example.com", authkit.PASSWORD)
    first = client.cookies["cl_refresh"]

    response = client.post("/auth/refresh")
    assert response.status_code == 200 and response.json()["access_token"]
    second = client.cookies["cl_refresh"]
    assert second != first

    # An attacker replays the OLD cookie: refused, and the whole login ends...
    client.cookies.set("cl_refresh", first, path="/auth")
    assert client.post("/auth/refresh").status_code == 401
    # ...so the newest cookie (the real user's) stops working too.
    client.cookies.set("cl_refresh", second, path="/auth")
    assert client.post("/auth/refresh").status_code == 401
    assert "token.reuse_detected" in actions(db)


def test_logout_ends_the_refresh_token(client, db, authkit):
    authkit.make_user(db, "viewer")
    login_raw(client, "viewer@example.com", authkit.PASSWORD)
    saved = client.cookies["cl_refresh"]
    assert client.post("/auth/logout").status_code == 204
    client.cookies.set("cl_refresh", saved, path="/auth")
    assert client.post("/auth/refresh").status_code == 401


def test_refresh_without_cookie_or_with_garbage(client):
    assert client.post("/auth/refresh").status_code == 401
    client.cookies.set("cl_refresh", "garbage", path="/auth")
    assert client.post("/auth/refresh").status_code == 401


def test_expired_refresh_token_is_refused(client, db, authkit):
    authkit.make_user(db, "viewer")
    login_raw(client, "viewer@example.com", authkit.PASSWORD)
    with db.begin() as conn:
        conn.exec_driver_sql("update meta.refresh_tokens set expires_at = now()")
    assert client.post("/auth/refresh").status_code == 401


# ------------------------------------------------------------------ new users + passwords
def test_admin_creates_a_user_who_must_change_the_password(client, db, h):
    response = client.post("/users", headers=h.admin, json={
        "email": "Ana@Example.com", "full_name": "Ana Tamm", "role": "operator"})
    assert response.status_code == 201
    temp = response.json()["temporary_password"]
    assert response.json()["user"]["email"] == "ana@example.com"

    token = login_raw(client, "ana@example.com", temp).json()["access_token"]
    first = {"Authorization": f"Bearer {token}"}
    blocked = client.get("/runs", headers=first)
    assert blocked.status_code == 403 and "change your password" in blocked.json()["detail"].lower()
    assert client.get("/auth/me", headers=first).status_code == 200

    changed = client.post("/auth/change-password", headers=first, json={
        "current_password": temp, "new_password": "My-Own-Long-Password-1"})
    assert changed.status_code == 200
    fresh = {"Authorization": f"Bearer {changed.json()['access_token']}"}
    assert client.post("/transform", headers=fresh).status_code == 202      # operator
    assert client.get("/auth/me", headers=first).status_code == 401         # old token ended


@pytest.mark.parametrize("current, new, words", [
    ("wrong-current-pass", "My-Own-Long-Password-1", "current password is wrong"),
    ("Correct-Horse-Battery-9", "short", "12 to 128"),
    ("Correct-Horse-Battery-9", "viewer-is-my-password", "email name"),
    ("Correct-Horse-Battery-9", "Correct-Horse-Battery-9", "different"),
])
def test_bad_password_changes(client, h, current, new, words):
    response = client.post("/auth/change-password", headers=h.viewer,
                           json={"current_password": current, "new_password": new})
    assert response.status_code == 400 and words in response.json()["detail"]


def test_reset_password(client, db, h):
    vid = user_id(db, "viewer@example.com")
    temp = client.post(f"/users/{vid}/reset-password", headers=h.admin).json()[
        "temporary_password"]
    assert client.get("/runs", headers=h.viewer).status_code == 401          # logged out
    assert login_raw(client, "viewer@example.com", "Correct-Horse-Battery-9").status_code == 401
    assert login_raw(client, "viewer@example.com", temp).json()["user"]["must_change_password"]


@pytest.mark.parametrize("body, code", [
    ({"email": "ADMIN@example.com", "full_name": "Copy", "role": "viewer"}, 409),
    ({"email": "not-an-email", "full_name": "X", "role": "viewer"}, 400),
    ({"email": "x@example.com", "full_name": "X", "role": "superuser"}, 422),
    ({"email": "x@example.com", "full_name": "  ", "role": "viewer"}, 400),
])
def test_bad_new_users(client, h, body, code):
    assert client.post("/users", headers=h.admin, json=body).status_code == code


def test_unknown_user_is_404(client, h):
    response = client.patch("/users/999999", json={"role": "viewer"}, headers=h.admin)
    assert response.status_code == 404


# ------------------------------------------------------------------ never lock everyone out
def test_admin_cannot_demote_or_deactivate_themselves(client, db, h):
    aid = user_id(db, "admin@example.com")
    for body in ({"role": "viewer"}, {"is_active": False}):
        response = client.patch(f"/users/{aid}", json=body, headers=h.admin)
        assert response.status_code == 403
    assert client.get("/users", headers=h.admin).status_code == 200


def test_two_admins_cannot_remove_each_other_at_the_same_time(db, authkit):
    """Admin A's request still holds an old copy of A (role=admin) while admin B
    has just demoted A. A's action must re-check A in the database and fail,
    or both would be demoted and nobody could manage users any more."""
    a = authkit.make_user(db, "admin", "a@example.com")
    b = authkit.make_user(db, "admin", "b@example.com")
    with Session(db) as session_a, Session(db) as session_b:
        stale_a = session_a.get(User, a.id)                     # loaded: role=admin
        auth.change_role(session_b, session_b.get(User, b.id), a.id, "viewer")
        with pytest.raises(auth.NotAllowed, match="admin role"):
            auth.change_role(session_a, stale_a, b.id, "viewer")
    with Session(db) as s:
        assert s.get(User, b.id).role == "admin"


def test_audit_log(client, db, h):
    vid = user_id(db, "viewer@example.com")
    client.patch(f"/users/{vid}", json={"role": "operator"}, headers=h.admin)
    [entry] = client.get("/audit-log", headers=h.admin,
                         params={"user_id": vid}).json()[:1]
    assert entry["action"] == "user.role_changed"
    assert entry["details"] == {"old": "viewer", "new": "operator"}
    assert entry["actor_user_id"] == user_id(db, "admin@example.com")
    assert client.get("/audit-log", headers=h.viewer).status_code == 403


def test_cors_allows_the_frontend_with_cookies(client):
    response = client.options("/auth/refresh", headers={
        "Origin": "http://localhost:3001", "Access-Control-Request-Method": "POST"})
    assert response.headers["access-control-allow-origin"] == "http://localhost:3001"
    assert response.headers["access-control-allow-credentials"] == "true"
    other = client.options("/auth/refresh", headers={
        "Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in other.headers


# ------------------------------------------------------------------ CLI
def test_cli_create_admin(db, monkeypatch):
    monkeypatch.setattr("commercelake.cli.get_engine", lambda: db)
    monkeypatch.setenv("ADMIN_PASSWORD", "Very-Long-Admin-Pass-1")
    assert cli(["create-admin", "--email", "Boss@Example.com", "--name", "Boss"]) == 0
    with Session(db) as s:
        boss = s.scalar(select(User).where(User.email == "boss@example.com"))
    assert boss.role == "admin" and not boss.must_change_password
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    assert cli(["create-admin", "--email", "x@example.com", "--name", "X"]) == 1
