import os
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from authlib.integrations.starlette_client import OAuth
from fastapi import Request
from fastapi.responses import RedirectResponse


DB = Path(__file__).resolve().parents[2] / "data" / "edu_ui_auth.sqlite3"
DB.parent.mkdir(parents=True, exist_ok=True)
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "")
SESSION_SECRET = os.getenv("SESSION_SECRET", "change-this-session-secret-before-deploy")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "").lower() in ("1", "true", "yes")
SESSION_MAX_AGE = 60 * 60 * 24 * 30


def connect():
    connection = sqlite3.connect(DB, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize():
    with connect() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users(
                google_sub TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                name TEXT NOT NULL,
                picture TEXT NOT NULL DEFAULT '',
                class_level TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                last_seen TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ratings(
                google_sub TEXT PRIMARY KEY,
                stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
                comment TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                FOREIGN KEY(google_sub) REFERENCES users(google_sub)
            )
        """)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(users)").fetchall()}
        if "class_level" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN class_level TEXT DEFAULT ''")


def upsert_user(userinfo):
    google_sub = str(userinfo.get("sub") or "")
    email = str(userinfo.get("email") or "").strip().lower()
    name = str(userinfo.get("name") or email.split("@")[0] or "Người học").strip()
    picture = str(userinfo.get("picture") or "").strip()
    if not google_sub or not email:
        raise ValueError("Google không trả đủ thông tin tài khoản.")
    now = datetime.now(timezone.utc).isoformat()
    with connect() as connection:
        connection.execute("""
            INSERT INTO users(google_sub,email,name,picture,created_at,last_seen)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(google_sub) DO UPDATE SET
                email=excluded.email,name=excluded.name,picture=excluded.picture,last_seen=excluded.last_seen
        """, (google_sub, email, name, picture, now, now))
    return {"id": google_sub, "email": email, "name": name, "picture": picture}


def get_user(google_sub):
    with connect() as connection:
        row = connection.execute(
            "            SELECT google_sub,email,name,picture,class_level FROM users WHERE google_sub=?",
            (google_sub,)
        ).fetchone()
    return dict(row) if row else None


def touch_user(google_sub):
    now = datetime.now(timezone.utc).isoformat()
    with connect() as connection:
        connection.execute(
            "UPDATE users SET last_seen=? WHERE google_sub=?",
            (now, google_sub)
        )


def save_class_level(google_sub, class_level):
    value = str(class_level or "").strip()[:20]
    with connect() as connection:
        connection.execute(
            "UPDATE users SET class_level=? WHERE google_sub=?",
            (value, google_sub)
        )
    return value


oauth = OAuth()
if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )


async def google_login(request: Request):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return RedirectResponse("/login?error=config", status_code=302)
    redirect_uri = GOOGLE_REDIRECT_URI or str(request.url_for("google_callback"))
    return await oauth.google.authorize_redirect(request, redirect_uri)


async def google_callback(request: Request):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return RedirectResponse("/login?error=config", status_code=302)
    try:
        token = await oauth.google.authorize_access_token(request)
        userinfo = token.get("userinfo")
        if not userinfo:
            userinfo = await oauth.google.parse_id_token(request, token)
        user = upsert_user(userinfo)
    except Exception:
        return RedirectResponse("/login?error=google", status_code=302)
    request.session.clear()
    request.session["user_id"] = user["id"]
    request.session["email"] = user["email"]
    return RedirectResponse("/", status_code=302)


def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=302)

