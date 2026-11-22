"""User management (admin only): create users, change roles, deactivate,
reset passwords, and read the audit log. The safety rules (not yourself,
never the last admin) live in core/auth.py, so the CLI follows them too."""

from __future__ import annotations

from fastapi import APIRouter, status
from sqlalchemy import select

from commercelake.api.deps import Admin, DbSession, Page
from commercelake.api.schemas import (
    AuditOut,
    NewUserOut,
    TemporaryPasswordOut,
    UserCreateIn,
    UserOut,
    UserUpdateIn,
)
from commercelake.core import auth
from commercelake.core.models import AuditLog, User

router = APIRouter(tags=["users"])


@router.get("/users", response_model=list[UserOut])
def list_users(session: DbSession, _: Admin) -> list[User]:
    return list(session.scalars(select(User).order_by(User.id)))


@router.post("/users", response_model=NewUserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreateIn, session: DbSession, admin: Admin) -> NewUserOut:
    """The server makes the temporary password, so admins never choose weak ones."""
    password = auth.temporary_password()
    user = auth.create_user(session, email=body.email, full_name=body.full_name,
                            role=body.role, password=password, actor=admin)
    return NewUserOut(user=UserOut.model_validate(user), temporary_password=password)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdateIn, session: DbSession, admin: Admin) -> User:
    """Change the role and/or turn the account on or off. Works on the user's next request."""
    user = auth.get_user(session, user_id)
    if body.role is not None:
        user = auth.change_role(session, admin, user_id, body.role)
    if body.is_active is not None:
        user = auth.set_active(session, admin, user_id, body.is_active)
    return user


@router.post("/users/{user_id}/reset-password", response_model=TemporaryPasswordOut)
def reset_password(user_id: int, session: DbSession, admin: Admin) -> TemporaryPasswordOut:
    """New temporary password (shown once). Ends all the user's logins."""
    return TemporaryPasswordOut(temporary_password=auth.reset_password(session, admin, user_id))


@router.get("/audit-log", response_model=list[AuditOut])
def audit_log(session: DbSession, _: Admin, page: Page,
              user_id: int | None = None) -> list[AuditLog]:
    query = select(AuditLog)
    if user_id is not None:
        query = query.where((AuditLog.target_user_id == user_id)
                            | (AuditLog.actor_user_id == user_id))
    return list(session.scalars(query.order_by(AuditLog.id.desc())
                                .limit(page.limit).offset(page.offset)))
