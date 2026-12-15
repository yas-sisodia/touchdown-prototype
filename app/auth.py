"""Accounts, password hashing and session cookies.

Kept deliberately small: passwords are hashed with PBKDF2-SHA256 (Python standard library), a session is a
random token in an HttpOnly cookie, and only a SHA-256 hash of the token is stored in the database.
"""
import hashlib
import hmac
import os
import re
import secrets

from . import db

COOKIE = "__session"
SESSION_DAYS = 14
ITERATIONS = 200_000
ROLES = ("student", "counsellor", "admin")
STAFF = ("counsellor", "admin")
MIN_PASSWORD = 8
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Demo accounts created on first start (see README). Change or delete them before any real use.
DEMO_USERS = [
    ("Admin (demo)", "admin@touchdown.test", "admin123", "admin", None),
    ("Counsellor (demo)", "counsellor@touchdown.test", "counsel123", "counsellor", None),
    ("Aarav (demo)", "aarav.demo@example.com", "student123", "student", "aarav.demo@example.com"),
    ("Diya (demo)", "diya.demo@example.com", "student123", "student", "diya.demo@example.com"),
    ("Kabir (demo)", "kabir.demo@example.com", "student123", "student", "kabir.demo@example.com"),
]


class LoginRequired(Exception):
    """Raised when a page needs a signed-in user."""


class Forbidden(Exception):
    """Raised when the signed-in user's role may not see a page."""


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, digest = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
    return hmac.compare_digest(calc.hex(), digest)


def normalise_email(email: str) -> str:
    return email.strip().lower()


def validate(email: str, password: str) -> str | None:
    """Returns an error message, or None when the email and password are acceptable."""
    if not EMAIL_RE.match(email):
        return "Enter a valid email address."
    if len(password) < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters."
    return None


def create_user(conn, name: str, email: str, password: str, role: str, student_id: int | None = None) -> int:
    if role not in ROLES:
        raise ValueError("unknown role")
    with db.tx(conn):
        return conn.execute(
            "INSERT INTO users (name, email, password_hash, role, student_id) VALUES (?,?,?,?,?)",
            (name.strip(), normalise_email(email), hash_password(password), role, student_id)).lastrowid


def get_by_email(conn, email: str) -> dict | None:
    return db.one(conn, "SELECT * FROM users WHERE email = ?", (normalise_email(email),))


def authenticate(conn, email: str, password: str) -> dict | None:
    user = get_by_email(conn, email)
    if user is None:
        verify_password(password, hash_password("timing"))   # similar response time for unknown emails
        return None
    return user if verify_password(password, user["password_hash"]) else None


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    with db.tx(conn):
        conn.execute("DELETE FROM sessions WHERE expires_at < datetime('now')")
        conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?,?, datetime('now', ?))",
                     (_token_hash(token), user_id, f"+{SESSION_DAYS} days"))
    return token


def end_session(conn, token: str | None) -> None:
    if token:
        with db.tx(conn):
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def user_for_token(conn, token: str | None) -> dict | None:
    if not token:
        return None
    user = db.one(conn, """SELECT u.id, u.name, u.email, u.role, u.student_id FROM sessions s
                           JOIN users u ON u.id = s.user_id
                           WHERE s.token_hash = ? AND s.expires_at > datetime('now')""", (_token_hash(token),))
    return user


def set_cookie(response, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, secure=bool(os.environ.get("RENDER")),   # RENDER: set on Render, which is https only
                        samesite="lax", path="/")


def safe_next(url: str | None, default: str) -> str:
    """Only allow redirects back into this site."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return default


def home_for(user: dict) -> str:
    if user["role"] == "student":
        return f"/journey/{user['student_id']}" if user["student_id"] else "/ask"
    return "/admin"


def ensure_admin(conn, email: str | None, password: str | None) -> None:
    """Public deployments get one real admin from the environment instead of the demo accounts."""
    if not email or not password:
        raise RuntimeError("Set ADMIN_EMAIL and ADMIN_PASSWORD")
    if get_by_email(conn, email) is None:
        error = validate(normalise_email(email), password)
        if error:
            raise RuntimeError(f"ADMIN_EMAIL / ADMIN_PASSWORD: {error}")
        create_user(conn, "Admin", email, password, "admin")


def seed_users(conn) -> None:
    """Create the demo accounts once, linking demo students to their timelines."""
    if db.scalar(conn, "SELECT COUNT(*) FROM users"):
        return
    for name, email, password, role, student_email in DEMO_USERS:
        sid = None
        if student_email:
            sid = db.scalar(conn, "SELECT id FROM students WHERE email = ? ORDER BY id LIMIT 1", (student_email,))
            if sid is None:
                continue
        create_user(conn, name, email, password, role, sid)
