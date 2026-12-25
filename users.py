"""Site users: sign up, sign in, sessions, and a private view of the store for each user."""
import asyncio
import hashlib
import hmac
import re
import secrets
import time

SESSION_SECONDS = 30 * 86400
NAME_RULE = re.compile(r"[A-Za-z0-9_.@+-]{3,64}")
MIN_PASSWORD = 8
# Counters shared by everyone, so chat ids (and the running requests keyed by them) never collide.
SHARED = ("RAILWAY_LAST_ID", "AI_LAST_ID")


class UserStore:
    """The store as one user sees it: every key is private, except the shared counters."""

    def __init__(self, base, uid):
        self.base, self.uid = base, uid

    def _key(self, key):
        return key if key in SHARED else f"u{self.uid}:{key}"

    def get(self, key, default=None):
        return self.base.get(self._key(key), default)

    def set(self, key, value):
        self.base.set(self._key(key), value)


def prepare(db):
    if not db.get("SESSION_SECRET"):
        db.set("SESSION_SECRET", secrets.token_hex(32))


def find(db, uid):
    return next((u for u in db.get("USERS", {}).values() if u["id"] == uid), None)


async def _hash(password, salt):
    digest = await asyncio.to_thread(hashlib.scrypt, password.encode(), salt=bytes.fromhex(salt),
                                     n=2 ** 14, r=8, p=1)
    return digest.hex()


async def create(db, name, password):
    """Returns the new user. The caller holds the sign-in lock."""
    if not NAME_RULE.fullmatch(name):
        raise ValueError("Username: 3 to 64 English letters, digits or . _ - @ +")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters")
    rows = db.get("USERS", {})
    if name.casefold() in rows:
        raise ValueError("This username is taken")
    salt = secrets.token_hex(16)
    user = {"id": max((u["id"] for u in rows.values()), default=0) + 1, "name": name, "salt": salt,
            "hash": await _hash(password, salt), "created": int(time.time())}
    rows[name.casefold()] = user
    db.set("USERS", rows)
    return user


async def check(db, name, password):
    """The user with this name and password, or None."""
    user = db.get("USERS", {}).get(name.casefold())
    # Hash even for an unknown name, so the answer time does not tell which names exist.
    digest = await _hash(password, user["salt"] if user else "00" * 16)
    return user if user and hmac.compare_digest(digest, user["hash"]) else None


async def set_password(db, uid, password):
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters")
    rows = db.get("USERS", {})
    for user in rows.values():
        if user["id"] == uid:
            user["salt"] = secrets.token_hex(16)
            user["hash"] = await _hash(password, user["salt"])
    db.set("USERS", rows)


def _sign(db, user, expires):
    # The password hash is part of it: changing the password ends the other sessions.
    text = f"{user['id']}.{expires}.{user['hash']}"
    return hmac.new(db.get("SESSION_SECRET").encode(), text.encode(), hashlib.sha256).hexdigest()


def session(db, user):
    expires = int(time.time()) + SESSION_SECONDS
    return f"{user['id']}.{expires}.{_sign(db, user, expires)}"


def from_session(db, cookie):
    parts = cookie.split(".")
    if len(parts) != 3 or not (parts[0].isdigit() and parts[1].isdigit()) or int(parts[1]) < time.time():
        return None
    user = find(db, int(parts[0]))
    if user and hmac.compare_digest(parts[2].encode(), _sign(db, user, int(parts[1])).encode()):
        return user
    return None
