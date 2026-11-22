"""Users, passwords, tokens and roles. Plain functions: the API and the CLI use them.

Passwords: hashed with Argon2id (slow on purpose, so stolen hashes are hard to crack).
Access token: a JWT, valid 15 minutes, sent as "Authorization: Bearer <token>".
  It holds only the user id and token_version. The ROLE is read from the database
  on every request, so a role change or deactivation works on the next request.
Refresh token: random, valid 7 days, kept in an httpOnly cookie. Only its SHA-256
  is stored. Each use replaces it; using an old one again means it was stolen,
  so the whole login ("family") is ended.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from commercelake.core.models import ROLES, AuditLog, RefreshToken, User

ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}
ISSUER = "commercelake"
ALGORITHM = "HS256"
MAX_FAILED_LOGINS = 5
LOCK_TIME = timedelta(minutes=15)
MIN_PASSWORD, MAX_PASSWORD = 12, 128

LOGIN_FAILED = ("Wrong email or password (after 5 failed tries an account is "
                "locked for 15 minutes)")

_hasher = PasswordHasher() 
_DUMMY_HASH = _hasher.hash("not-a-real-password-just-for-timing")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(Exception):
    """Not logged in, or the login/token is not valid (HTTP 401)."""


class NotAllowed(Exception):
    """Logged in, but this action is not allowed (HTTP 403)."""


class UserError(Exception):
    """Bad input for a user action (HTTP 400)."""


class UserExists(UserError):
    """(HTTP 409)"""


class UserNotFound(UserError):
    """(HTTP 404)"""


@dataclass
class TokenSettings:
    secret: str
    access_minutes: int = 15
    refresh_days: int = 7


def now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def check_new_password(password: str, email: str) -> None:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise UserError(f"The password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters")
    name = email.split("@")[0]
    if len(name) >= 3 and name in password.lower():
        raise UserError("The password must not contain your email name")


def temporary_password() -> str:
    return secrets.token_urlsafe(12)


def normalize_email(email: str) -> str:
    email = email.strip().lower()
    if len(email) > 254 or not _EMAIL.match(email):
        raise UserError("This is not a valid email address")
    return email


# ------------------------------------------------------------------ audit
def audit(session: Session, action: str, actor: User | None = None,
          target: User | None = None, **details: Any) -> None:
    session.add(AuditLog(action=action, actor_user_id=actor.id if actor else None,
                         target_user_id=target.id if target else None, details=details))


# ------------------------------------------------------------------ users
def get_user(session: Session, user_id: int, *, lock: bool = False) -> User:
    query = select(User).where(User.id == user_id)
    user = session.scalar(query.with_for_update() if lock else query)
    if user is None:
        raise UserNotFound(f"No user with id {user_id}")
    return user


def create_user(session: Session, *, email: str, full_name: str, role: str, password: str,
                actor: User | None = None, must_change_password: bool = True) -> User:
    email = normalize_email(email)
    if role not in ROLES:
        raise UserError(f"Role must be one of: {', '.join(ROLES)}")
    if not full_name.strip():
        raise UserError("The name must not be empty")
    check_new_password(password, email)
    if session.scalar(select(User.id).where(User.email == email)) is not None:
        raise UserExists(f"A user with email {email} already exists")
    user = User(email=email, full_name=full_name.strip(), role=role,
                password_hash=hash_password(password),
                must_change_password=must_change_password,
                created_by_id=actor.id if actor else None)
    session.add(user)
    session.flush()
    audit(session, "user.created", actor, user, role=role)
    session.commit()
    return user


def authenticate(session: Session, email: str, password: str) -> User:
    """Check a login. Counts failures and locks the account after 5 in a row."""
    try:
        email = normalize_email(email)
    except UserError:
        email = ""
    user = session.scalar(select(User).where(User.email == email).with_for_update())
    t = now()
    if user is None or (user.locked_until and user.locked_until > t):
        verify_password(_DUMMY_HASH, password)
        raise AuthError(LOGIN_FAILED)

    if not verify_password(user.password_hash, password):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED_LOGINS:
            user.locked_until, user.failed_logins = t + LOCK_TIME, 0
            audit(session, "user.locked", None, user, minutes=LOCK_TIME.seconds // 60)
        session.commit()
        raise AuthError(LOGIN_FAILED)
    if not user.is_active:
        raise AuthError(LOGIN_FAILED)

    user.failed_logins, user.locked_until, user.last_login_at = 0, None, t
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    session.commit()
    return user


def _end_all_sessions(session: Session, user: User) -> None:
    """Old access tokens stop working (version) and refresh tokens are revoked."""
    user.token_version += 1
    session.execute(update(RefreshToken)
                    .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
                    .values(revoked_at=now()))


def change_own_password(session: Session, user: User, current: str, new: str) -> None:
    if not verify_password(user.password_hash, current):
        raise UserError("The current password is wrong")
    if current == new:
        raise UserError("The new password must be different")
    check_new_password(new, user.email)
    user.password_hash = hash_password(new)
    user.must_change_password = False
    user.updated_at = now()
    _end_all_sessions(session, user)
    audit(session, "user.password_changed", user, user)
    session.commit()


# ------------------------------------------------------------------ admin actions
def _lock_for_admin_action(session: Session, actor: User, user_id: int) -> User:
    """Lock the actor's and the target's rows (in id order, so two admins can never
    deadlock), then check the actor is STILL an active admin. Without this, two admins
    removing each other at the same moment could leave no admin at all."""
    for uid in sorted({actor.id, user_id}):
        get_user(session, uid, lock=True)
    session.refresh(actor)
    if actor.role != "admin" or not actor.is_active:
        raise NotAllowed("This needs the admin role")
    return get_user(session, user_id)


def _check_not_last_admin(session: Session, target: User) -> None:
    others = session.scalar(select(func.count()).select_from(User).where(
        User.role == "admin", User.is_active, User.id != target.id))
    if target.role == "admin" and target.is_active and others == 0:
        raise NotAllowed("This is the last active admin; make another admin first")


def change_role(session: Session, actor: User, user_id: int, role: str) -> User:
    if role not in ROLES:
        raise UserError(f"Role must be one of: {', '.join(ROLES)}")
    target = _lock_for_admin_action(session, actor, user_id)
    if target.id == actor.id:
        raise NotAllowed("You cannot change your own role")
    if target.role == role:
        return target
    if role != "admin":
        _check_not_last_admin(session, target)
    old, target.role, target.updated_at = target.role, role, now()
    audit(session, "user.role_changed", actor, target, old=old, new=role)
    session.commit()
    return target


def set_active(session: Session, actor: User, user_id: int, active: bool) -> User:
    target = _lock_for_admin_action(session, actor, user_id)
    if target.id == actor.id:
        raise NotAllowed("You cannot deactivate yourself")
    if target.is_active == active:
        return target
    if not active:
        _check_not_last_admin(session, target)
        _end_all_sessions(session, target)
    target.is_active, target.updated_at = active, now()
    target.failed_logins, target.locked_until = 0, None
    audit(session, "user.activated" if active else "user.deactivated", actor, target)
    session.commit()
    return target


def reset_password(session: Session, actor: User, user_id: int) -> str:
    """Give the user a new temporary password (returned ONCE, never stored in clear)."""
    target = _lock_for_admin_action(session, actor, user_id)
    password = temporary_password()
    target.password_hash = hash_password(password)
    target.must_change_password = True
    target.failed_logins, target.locked_until, target.updated_at = 0, None, now()
    _end_all_sessions(session, target)
    audit(session, "user.password_reset", actor, target)
    session.commit()
    return password


# ------------------------------------------------------------------ tokens
def create_access_token(user: User, settings: TokenSettings) -> str:
    t = now()
    claims = {"sub": str(user.id), "ver": user.token_version, "typ": "access",
              "iss": ISSUER, "iat": t, "exp": t + timedelta(minutes=settings.access_minutes)}
    return jwt.encode(claims, settings.secret, algorithm=ALGORITHM)


def user_from_access_token(session: Session, token: str, settings: TokenSettings) -> User:
    try:
        claims = jwt.decode(token, settings.secret, algorithms=[ALGORITHM], issuer=ISSUER,
                            options={"require": ["exp", "iat", "sub", "ver", "typ"]})
        if claims["typ"] != "access":
            raise jwt.InvalidTokenError("not an access token")
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise AuthError("Invalid or expired token") from None
    user = session.get(User, user_id)
    if user is None or not user.is_active or user.token_version != claims["ver"]:
        raise AuthError("This session has ended; log in again")
    return user


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_refresh_token(session: Session, user: User, settings: TokenSettings,
                        family_id: str | None = None) -> str:
    raw = secrets.token_urlsafe(32)
    session.add(RefreshToken(user_id=user.id, token_hash=_hash_token(raw),
                             family_id=family_id or str(uuid.uuid4()),
                             expires_at=now() + timedelta(days=settings.refresh_days)))
    session.commit()
    return raw


def rotate_refresh_token(session: Session, raw: str,
                         settings: TokenSettings) -> tuple[User, str]:
    """Swap a refresh token for a new one. Returns the user and the new token."""
    token = session.scalar(select(RefreshToken)
                           .where(RefreshToken.token_hash == _hash_token(raw))
                           .with_for_update())
    t = now()
    if token is None:
        raise AuthError("Invalid refresh token; log in again")
    if token.used_at or token.revoked_at:
        _revoke_family(session, token.family_id)
        if token.used_at:
            audit(session, "token.reuse_detected", None, get_user(session, token.user_id),
                  family=token.family_id)
        session.commit()
        raise AuthError("This session has ended; log in again")
    if token.expires_at <= t:
        raise AuthError("The session expired; log in again")
    user = get_user(session, token.user_id)
    if not user.is_active:
        raise AuthError("This session has ended; log in again")
    token.used_at = t
    return user, issue_refresh_token(session, user, settings, token.family_id)


def _revoke_family(session: Session, family_id: str) -> None:
    session.execute(update(RefreshToken)
                    .where(RefreshToken.family_id == family_id,
                           RefreshToken.revoked_at.is_(None))
                    .values(revoked_at=now()))


def logout(session: Session, raw: str | None) -> None:
    """End this login (its whole token family). Unknown tokens are ignored."""
    if raw:
        token = session.scalar(select(RefreshToken)
                               .where(RefreshToken.token_hash == _hash_token(raw)))
        if token:
            _revoke_family(session, token.family_id)
            session.commit()
