import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import uuid4

import jwt

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
)

from pwdlib import PasswordHash
from pydantic import BaseModel, Field

from app.services.video_jobs import database
from app.core.config import settings


router = APIRouter(
    prefix="/auth",
    tags=["用户认证"],
)

passwords = PasswordHash.recommended()

secret = secrets.token_bytes(32)

class Credentials(BaseModel):
    username: str = Field(
        pattern=r"^[a-zA-Z0-9_]{3,32}$"
    )

    password: str = Field(
        min_length=10,
        max_length=128,
    )

def init_users():
    with database() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL
            )
        """)

def auth_limit(request: Request):
    peer = request.client.host if request.client else "unknown"
    request.app.state.limits.check("auth", peer, settings.AUTH_PER_MINUTE)


@router.post("/register", status_code=201, dependencies=[Depends(auth_limit)])
def register(data: Credentials):
    digest = passwords.hash(data.password)

    with database() as conn:
        inserted = conn.execute("""
            INSERT INTO users (
                user_id,
                username,
                password_hash
            )
            VALUES (?, ?, ?)
            ON CONFLICT(username) DO NOTHING
        """, (
            uuid4().hex,
            data.username,
            digest,
        ))

        if inserted.rowcount == 0:
            raise HTTPException(
                status_code=409,
                detail="用户名已存在",
            )

    return {
        "username": data.username
    }

@router.post("/login", dependencies=[Depends(auth_limit)])
def login(data: Credentials, response: Response):
    with database() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?",
            (data.username,),
        ).fetchone()

    if user is None or not passwords.verify(
        data.password, user["password_hash"]
    ):
        raise HTTPException(
            status_code=401,
            detail="用户名或密码错误",
        )

    token = jwt.encode(
        {
            "sub": user["user_id"],
            "exp": datetime.now(timezone.utc)
            + timedelta(hours=2),
        },
        secret,
        algorithm="HS256",
    )

    response.set_cookie(
        key="bianying_token",
        value=token,
        httponly=True,
        samesite="strict",
        max_age=7200,
    )

    return {
        "username": user["username"]
    }

def current_user(request: Request) -> str:
    token = request.cookies.get("bianying_token")

    if not token:
        raise HTTPException(
            status_code=401,
            detail="请先登录",
        )

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={
                "require": ["sub", "exp"]
            },
        )

    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=401,
            detail="登录已失效，请重新登录",
        ) from None

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        request.app.state.limits.check("write", payload["sub"], settings.WRITES_PER_MINUTE)
    return payload["sub"]


CurrentUser = Annotated[
    str,
    Depends(current_user)
]

@router.post("/logout")
def logout(response: Response):
    response.delete_cookie("bianying_token")

    return {
        "ok": True
    }
