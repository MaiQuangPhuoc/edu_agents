import os
import hashlib
import hmac
import logging
import re
import secrets
import uuid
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
AUTH_REQUIRED = os.getenv("AUTH_REQUIRED", "true").lower() in ("1", "true", "yes")
CAPTCHA_FILE = Path(__file__).resolve().parents[2] / "data" / "capcha" / "capcha.md"
logger = logging.getLogger(__name__)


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
                auth_provider TEXT NOT NULL DEFAULT 'google',
                password_hash TEXT NOT NULL DEFAULT '',
                plan TEXT NOT NULL DEFAULT 'free',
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
        connection.execute("""
            CREATE TABLE IF NOT EXISTS captcha_tokens(
                token TEXT PRIMARY KEY,
                answer TEXT NOT NULL,
                expires_at REAL NOT NULL
            )
        """)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(users)").fetchall()}
        if "class_level" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN class_level TEXT DEFAULT ''")
        if "auth_provider" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN auth_provider TEXT NOT NULL DEFAULT 'google'")
        if "password_hash" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN password_hash TEXT NOT NULL DEFAULT ''")
        if "plan" not in columns:
            try:
                connection.execute("ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free'")
            except sqlite3.OperationalError as error:
                if "duplicate column name" not in str(error).lower():
                    raise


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
            INSERT INTO users(google_sub,email,name,picture,auth_provider,created_at,last_seen)
            VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(google_sub) DO UPDATE SET
                email=excluded.email,name=excluded.name,picture=excluded.picture,last_seen=excluded.last_seen
        """, (google_sub, email, name, picture, "google", now, now))
    return {"id": google_sub, "email": email, "name": name, "picture": picture}


def get_user(google_sub):
    with connect() as connection:
        row = connection.execute(
            "SELECT google_sub,email,name,picture,class_level,auth_provider,plan FROM users WHERE google_sub=?",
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


def save_plan(google_sub, plan):
    allowed = {"free", "base", "extended", "advanced"}
    value = str(plan or "free").strip().lower()
    if value not in allowed:
        raise ValueError("Gói dịch vụ không hợp lệ.")
    with connect() as connection:
        connection.execute(
            "UPDATE users SET plan=? WHERE google_sub=?",
            (value, google_sub)
        )
    return value


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 200_000).hex()
    return f"pbkdf2_sha256$200000${salt}${digest}"


def verify_password(password, stored):
    try:
        algorithm, iterations, salt, digest = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("ascii"), int(iterations)
        ).hex()
        return hmac.compare_digest(candidate, digest)
    except (AttributeError, ValueError):
        return False


def create_captcha(request):
    try:
        lines = CAPTCHA_FILE.read_text(encoding="utf-8-sig").splitlines()
    except OSError as error:
        raise RuntimeError(f"Không đọc được file captcha: {CAPTCHA_FILE}") from error
    codes = []
    for line in lines:
        match = re.fullmatch(r"\s*\d+\s*\.\s*([A-Za-z0-9]+)\s*", line)
        if match:
            codes.append(match.group(1))
    if not codes:
        raise RuntimeError(f"File captcha không có mã hợp lệ: {CAPTCHA_FILE}")
    code = secrets.choice(codes)
    token = secrets.token_urlsafe(24)
    expires_at = datetime.now(timezone.utc).timestamp() + 600
    with connect() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO captcha_tokens(token,answer,expires_at) VALUES(?,?,?)",
            (token, code, expires_at)
        )
        connection.execute(
            "DELETE FROM captcha_tokens WHERE expires_at<?",
            (datetime.now(timezone.utc).timestamp(),)
        )
    request.state.captcha_token = token
    return code


def validate_captcha(request, answer):
    token = request.cookies.get("eduagent_captcha")
    if not token:
        return False
    now = datetime.now(timezone.utc).timestamp()
    with connect() as connection:
        row = connection.execute(
            "SELECT answer,expires_at FROM captcha_tokens WHERE token=?",
            (token,)
        ).fetchone()
        connection.execute("DELETE FROM captcha_tokens WHERE token=?", (token,))
    if not row or row["expires_at"] < now:
        return False
    return str(answer or "").strip().casefold() == row["answer"].casefold()


def register_email(name, email, password):
    name = str(name or "").strip()[:100]
    email = str(email or "").strip().lower()
    password = str(password or "")
    if not name:
        raise ValueError("Vui lòng nhập họ tên.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("Email không hợp lệ.")
    if len(password) < 8:
        raise ValueError("Mật khẩu phải có ít nhất 8 ký tự.")
    with connect() as connection:
        existing = connection.execute(
            "SELECT google_sub FROM users WHERE email=?",
            (email,)
        ).fetchone()
        if existing:
            raise ValueError("Email này đã được đăng ký.")
        google_sub = f"email:{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc).isoformat()
        connection.execute("""
            INSERT INTO users(google_sub,email,name,picture,class_level,auth_provider,password_hash,created_at,last_seen)
            VALUES(?,?,?,?,?,?,?,?,?)
        """, (google_sub, email, name, "", "", "email", password_hash(password), now, now))
    return {"id": google_sub, "email": email, "name": name, "picture": ""}


def login_email(email, password):
    email = str(email or "").strip().lower()
    with connect() as connection:
        row = connection.execute("""
            SELECT google_sub,email,name,picture,class_level,auth_provider,password_hash
            FROM users WHERE email=? AND auth_provider='email'
        """, (email,)).fetchone()
    if not row or not verify_password(str(password or ""), row["password_hash"]):
        raise ValueError("Email hoặc mật khẩu không đúng.")
    return {
        "id": row["google_sub"], "email": row["email"], "name": row["name"],
        "picture": row["picture"], "class_level": row["class_level"]
    }


oauth = OAuth()
_google_registered = False


def ensure_google_oauth():
    global _google_registered
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return False
    if not _google_registered:
        oauth.register(
            name="google",
            client_id=GOOGLE_CLIENT_ID,
            client_secret=GOOGLE_CLIENT_SECRET,
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email profile"},
        )
        _google_registered = True
    return True


async def google_login(request: Request):
    if not ensure_google_oauth():
        return RedirectResponse("/login?error=config", status_code=302)
    redirect_uri = GOOGLE_REDIRECT_URI or str(request.url_for("google_callback"))
    return await oauth.google.authorize_redirect(request, redirect_uri)


async def google_callback(request: Request):
    if not ensure_google_oauth():
        return RedirectResponse("/login?error=config", status_code=302)
    try:
        token = await oauth.google.authorize_access_token(request)
        userinfo = token.get("userinfo")
        if not userinfo:
            userinfo = await oauth.google.parse_id_token(request, token)
        user = upsert_user(userinfo)
    except Exception:
        logger.exception("Google OAuth callback failed")
        return RedirectResponse("/login?error=google", status_code=302)
    request.session.clear()
    request.session["user_id"] = user["id"]
    request.session["email"] = user["email"]
    return RedirectResponse("/", status_code=302)


def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=302)

