"""Sign in with Railway (OAuth): add an account without creating or pasting a token.

The email and the emailed code are typed on Railway's own page, never on this site.
An account added this way stores a handle ("oauth:<user id>") as its token; the real
access token lives an hour and is renewed here when a request needs it.
"""
import asyncio
import base64
import hashlib
import os
import secrets
import time
from urllib.parse import urlencode

import aiohttp

BASE = os.getenv("RAILWAY_OAUTH", "https://backboard.railway.com/oauth")
SCOPES = "openid email profile offline_access workspace:admin"
PREFIX = "oauth:"
PENDING_SECONDS = 600

_db = None
_pending = {}  # state -> {verifier, redirect, client, expires}
_locks = {}


class LoginError(Exception):
    pass


def use(db):
    global _db
    _db = db


async def _post(path, **kwargs):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with session.post(f"{BASE}/{path}", **kwargs) as response:
            try:
                data = await response.json(content_type=None)
            except ValueError:
                data = None
            if response.status >= 400 or not isinstance(data, dict):
                data = data if isinstance(data, dict) else {}
                error = LoginError(data.get("error_description") or data.get("error")
                                   or f"Railway returned HTTP {response.status}")
                error.code = data.get("error")
                raise error
            return data


async def _client(redirect):
    """This site's own OAuth client, registered once per address it is served from."""
    clients = _db.get("RAILWAY_OAUTH_CLIENTS", {})
    if redirect not in clients:
        data = await _post("register", json={
            "client_name": "WebRailway", "application_type": "web", "redirect_uris": [redirect],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post"})
        clients[redirect] = {"client_id": data["client_id"], "client_secret": data["client_secret"]}
        _db.set("RAILWAY_OAUTH_CLIENTS", clients)
    return clients[redirect]


async def start(redirect):
    """The Railway page to open, and the state that must come back from it."""
    client = await _client(redirect)
    now = time.time()
    for key in [k for k, v in _pending.items() if v["expires"] < now]:
        del _pending[key]
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    _pending[state] = {"verifier": verifier, "redirect": redirect, "client": client,
                       "expires": now + PENDING_SECONDS}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    query = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect,
             "scope": SCOPES, "prompt": "consent", "state": state,
             "code_challenge": challenge.decode(), "code_challenge_method": "S256"}
    return f"{BASE}/auth?{urlencode(query)}", state


async def finish(state, code):
    """Exchange the code of a finished sign-in. Returns (tokens, client)."""
    pending = _pending.pop(state, None)
    if not pending or pending["expires"] < time.time():
        raise LoginError("This sign-in expired. Start it again.")
    client = pending["client"]
    tokens = await _post("token", data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": pending["redirect"],
        "code_verifier": pending["verifier"], **client})
    if not tokens.get("refresh_token"):
        raise LoginError("Railway did not allow offline access. Sign in again and approve every item.")
    return tokens, client


def _entry(tokens, client):
    return {"access": tokens["access_token"], "refresh": tokens["refresh_token"],
            "expires": time.time() + int(tokens.get("expires_in") or 3600), "client": client}


def save(handle, tokens, client):
    rows = _db.get("RAILWAY_OAUTH_TOKENS", {})
    rows[handle] = _entry(tokens, client)
    _db.set("RAILWAY_OAUTH_TOKENS", rows)


def forget(handle):
    rows = _db.get("RAILWAY_OAUTH_TOKENS", {})
    if rows.pop(handle, None):
        _db.set("RAILWAY_OAUTH_TOKENS", rows)


async def access(handle):
    """A valid access token for a handle. Refresh tokens rotate, so one renewal at a time."""
    async with _locks.setdefault(handle, asyncio.Lock()):
        row = _db.get("RAILWAY_OAUTH_TOKENS", {}).get(handle)
        if not row:
            raise LoginError("This account is signed out. Use \"Sign in with Railway\" again.")
        if row["expires"] - 120 > time.time():
            return row["access"]
        try:
            tokens = await _post("token", data={
                "grant_type": "refresh_token", "refresh_token": row["refresh"], **row["client"]})
        except LoginError as exc:
            if getattr(exc, "code", None) == "invalid_grant":
                raise LoginError("Railway ended this sign-in. Use \"Sign in with Railway\" again.") from exc
            raise
        tokens.setdefault("refresh_token", row["refresh"])
        save(handle, tokens, row["client"])
        return tokens["access_token"]
