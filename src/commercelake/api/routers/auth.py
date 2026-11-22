"""Login, token refresh, logout, "who am I" and changing your own password.

The access token comes back in the JSON body; the frontend keeps it in memory
(not localStorage, where any injected script could read it). The refresh token
is set as a cookie the browser's JavaScript cannot read (httpOnly), sent only to
/auth/* (path) and never with requests started by another site (SameSite=Strict).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Response, status

from commercelake.api.deps import CurrentUser, DbSession, Tokens
from commercelake.api.schemas import ChangePasswordIn, LoginIn, TokenOut, UserOut
from commercelake.core import auth
from commercelake.core.config import ApiSettings, get_api_settings
from commercelake.core.models import User

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE = "cl_refresh"


def _tokens_response(response: Response, session, user: User, tokens: auth.TokenSettings,
                     settings: ApiSettings, family_id: str | None = None,
                     refresh: str | None = None) -> TokenOut:
    refresh = refresh or auth.issue_refresh_token(session, user, tokens, family_id)
    response.set_cookie(COOKIE, refresh, max_age=tokens.refresh_days * 86400, path="/auth",
                        httponly=True, secure=settings.cookie_secure, samesite="strict")
    return TokenOut(access_token=auth.create_access_token(user, tokens),
                    expires_in=tokens.access_minutes * 60, user=UserOut.model_validate(user))


ApiConfig = Annotated[ApiSettings, Depends(get_api_settings)]
RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE)]


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, response: Response, session: DbSession, tokens: Tokens,
          settings: ApiConfig) -> TokenOut:
    user = auth.authenticate(session, body.email, body.password)
    return _tokens_response(response, session, user, tokens, settings)


@router.post("/refresh", response_model=TokenOut)
def refresh(response: Response, session: DbSession, tokens: Tokens, settings: ApiConfig,
            cl_refresh: RefreshCookie = None) -> TokenOut:
    """New access token from the refresh cookie (the cookie is replaced too)."""
    if not cl_refresh:
        raise auth.AuthError("Not logged in")
    user, new_refresh = auth.rotate_refresh_token(session, cl_refresh, tokens)
    return _tokens_response(response, session, user, tokens, settings, refresh=new_refresh)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response, session: DbSession, cl_refresh: RefreshCookie = None) -> None:
    """Ends this login. Works without a valid access token (it may have expired)."""
    auth.logout(session, cl_refresh)
    response.delete_cookie(COOKIE, path="/auth")


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@router.post("/change-password", response_model=TokenOut)
def change_password(body: ChangePasswordIn, response: Response, user: CurrentUser,
                    session: DbSession, tokens: Tokens, settings: ApiConfig) -> TokenOut:
    """Change your own password. All your other logins end; you get fresh tokens."""
    auth.change_own_password(session, user, body.current_password, body.new_password)
    return _tokens_response(response, session, user, tokens, settings)
