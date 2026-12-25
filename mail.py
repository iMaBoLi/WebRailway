"""Temporary email: addresses at free disposable-mail services, with their inboxes.

The services keep a message only for a while, and anyone who knows an address can
read it. Each user's addresses are saved in their own store under MAIL_BOXES.
"""
import asyncio
import html
import json
import re
import secrets
import time
from datetime import datetime
from email.header import decode_header, make_header
from email.utils import parseaddr

import aiohttp
from aiohttp import web

from api import body, db_of, done, fail, routes
from railway import why

GUERRILLA = "https://api.guerrillamail.com/ajax.php"
MAILDROP = "https://api.maildrop.cc/graphql"
HARAKIRI = "https://harakirimail.com/api/v1"
KITTEN = "https://inboxkitten.com/api/v1/mail"

PROVIDERS = {
    "guerrilla": {"name": "Guerrilla Mail", "url": "https://www.guerrillamail.com", "keeps": "1 hour",
                  "domains": ["sharklasers.com", "guerrillamail.com", "guerrillamailblock.com", "grr.la",
                              "guerrillamail.net", "guerrillamail.org", "guerrillamail.biz", "spam4.me",
                              "pokemail.net"]},
    "maildrop": {"name": "Maildrop", "url": "https://maildrop.cc", "keeps": "about a day",
                 "domains": ["maildrop.cc"]},
    "harakiri": {"name": "HarakiriMail", "url": "https://harakirimail.com", "keeps": "about a day",
                 "domains": ["harakirimail.com"]},
    "kitten": {"name": "InboxKitten", "url": "https://inboxkitten.com", "keeps": "a few days",
               "domains": ["inboxkitten.com"]},
}
USER_RULE = re.compile(r"[a-z0-9](?:[a-z0-9._-]{0,38}[a-z0-9])?")
ID_RULE = re.compile(r"[A-Za-z0-9_=~-][A-Za-z0-9_=~.-]{0,300}")
BATCH = 20  # addresses made by one press; the total has no limit
MAX_BYTES = 2_000_000


class MailError(Exception):
    pass


async def _fetch(url, payload=None, as_json=True, **params):
    timeout = aiohttp.ClientTimeout(total=25)
    try:
        async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "WebRailway"}) as session:
            async with session.request("POST" if payload else "GET", url, json=payload,
                                       params=params or None) as response:
                if response.status == 429:
                    raise MailError("The mail service asks to slow down. Try again in a minute.")
                if response.status >= 400:
                    raise MailError(f"The mail service answered HTTP {response.status}")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    raw += chunk
                    if len(raw) > MAX_BYTES:
                        raise MailError("This message is too large to show")
        text = raw.decode("utf-8", "replace")
        return json.loads(text) if as_json else text
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        raise MailError(f"Could not reach the mail service: {why(exc)}") from exc


def _time(value):
    if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit():
        return int(float(value))
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _decoded(value):
    """Headers like =?utf-8?B?...?= as readable text."""
    try:
        return str(make_header(decode_header(value)))
    except (ValueError, LookupError):
        return value


def _row(mid, sender, subject, when):
    name, address = parseaddr(str(sender or ""))
    name, subject = _decoded(name), _decoded(str(subject or ""))
    return {"id": str(mid), "from": name or address or str(sender or "Unknown"), "address": address,
            "subject": subject or "(no subject)", "ts": _time(when)}


async def _guerrilla(box, function, **params):
    """A call inside a fresh session opened on this address."""
    session = await _fetch(GUERRILLA, f="set_email_user", email_user=box["user"], lang="en")
    return await _fetch(GUERRILLA, f=function, sid_token=session["sid_token"], **params)


async def _maildrop(query, **variables):
    data = await _fetch(MAILDROP, {"query": query, "variables": variables})
    if data.get("errors"):
        raise MailError(str(data["errors"][0].get("message")))
    return data["data"]


async def inbox(box):
    user, provider = box["user"], box["provider"]
    if provider == "guerrilla":
        rows = (await _guerrilla(box, "get_email_list", offset=0)).get("list") or []
        return [_row(m["mail_id"], m["mail_from"], html.unescape(m["mail_subject"]), m["mail_timestamp"])
                for m in rows]
    if provider == "maildrop":
        data = await _maildrop("query($m:String!){inbox(mailbox:$m){id headerfrom subject date}}", m=user)
        return [_row(m["id"], m["headerfrom"], m["subject"], m["date"]) for m in data["inbox"] or []]
    if provider == "harakiri":
        data = await _fetch(f"{HARAKIRI}/inbox/{user}")
        return [_row(m["_id"], m["from"], m["subject"], m["received"]) for m in data.get("emails") or []]
    found = {}
    for event in await _fetch(f"{KITTEN}/list", recipient=user):
        store, headers = event.get("storage") or {}, (event.get("message") or {}).get("headers") or {}
        if store.get("key"):
            mid = f"{store.get('region')}~{store['key']}"
            found[mid] = _row(mid, headers.get("from"), headers.get("subject"), event.get("timestamp"))
    return sorted(found.values(), key=lambda m: -m["ts"])


async def message(box, mid):
    """The body of one message, HTML or text."""
    user, provider = box["user"], box["provider"]
    if provider == "guerrilla":
        data = await _guerrilla(box, "fetch_email", email_id=mid)
        if not isinstance(data, dict):
            raise MailError("This message is gone")
        return data.get("mail_body") or ""
    if provider == "maildrop":
        # data is the whole raw mail, attachments included: ask for it only when there is no HTML.
        for field in ("html", "data"):
            query = "query($m:String!,$i:String!){message(mailbox:$m,id:$i){%s}}" % field
            found = (await _maildrop(query, m=user, i=mid)).get("message")
            if not found:
                raise MailError("This message is gone")
            if found.get(field):
                return found[field]
        return ""
    if provider == "harakiri":
        data = await _fetch(f"{HARAKIRI}/email/{mid}")
        if str(data.get("to", "")).split("@")[0].lower() != user:
            raise MailError("This message is gone")
        return data.get("bodyhtml") or data.get("bodytext") or ""
    region, _, key = mid.partition("~")
    return await _fetch(f"{KITTEN}/getHtml", as_json=False, region=region, key=key)


async def remove(box, mid):
    """Delete at the service where it can; the message is hidden here in any case."""
    if box["provider"] == "guerrilla":
        await _guerrilla(box, "del_email", **{"email_ids[]": mid})
    elif box["provider"] == "maildrop":
        await _maildrop("mutation($m:String!,$i:String!){delete(mailbox:$m,id:$i)}", m=box["user"], i=mid)


# ---------------------------------------------------------------- saved addresses

def boxes(db):
    return db.get("MAIL_BOXES", [])


def change_box(db, box_id, change):
    """Read and write in one step, so a slow service call cannot undo a newer change."""
    rows = boxes(db)
    for box in rows:
        if box["id"] == box_id:
            change(box)
    db.set("MAIL_BOXES", rows)


def _public(box):
    return {k: box.get(k) for k in ("id", "provider", "address", "label", "created", "unread")}


def _box(db, box_id):
    box = next((b for b in boxes(db) if b["id"] == box_id), None)
    if not box:
        raise web.HTTPNotFound(text='{"error": "No such address"}', content_type="application/json")
    return box


def _random_name():
    # Long and random: whoever knows an address can read it.
    return secrets.choice("abcdefghjkmnpqrstuvwxyz") + "".join(
        secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(11))


@routes.get("/api/mail")
async def mail_list(request):
    return web.json_response({"providers": [{"id": k, **v} for k, v in PROVIDERS.items()],
                              "boxes": [_public(b) for b in boxes(db_of(request))]})


@routes.post("/api/mail-create")
async def create(request):
    db, data = db_of(request), await body(request)
    chosen = str(data.get("provider") or "")
    if chosen and chosen not in PROVIDERS:
        return fail("No such mail service")
    domain = str(data.get("domain") or "")
    if domain and (not chosen or domain not in PROVIDERS[chosen]["domains"]):
        return fail("No such domain")
    name = str(data.get("name") or "").strip().lower()
    if name and not USER_RULE.fullmatch(name):
        return fail("Name: up to 40 English letters, digits, dots, _ or -")
    count = data.get("count")
    count = 1 if name else max(1, min(count if isinstance(count, int) else 1, BATCH))
    label = " ".join(str(data.get("label") or "").split())[:60]
    rows, made = boxes(db), []
    for _ in range(count):
        provider = chosen or secrets.choice(list(PROVIDERS))
        user = name or _random_name()
        address = f"{user}@{domain or secrets.choice(PROVIDERS[provider]['domains'])}"
        found = next((b for b in rows if b["address"] == address), None)
        if not found:
            found = {"id": secrets.token_hex(6), "provider": provider, "user": user, "address": address,
                     "label": label, "created": int(time.time()), "unread": 0, "seen": [], "hidden": []}
            rows.append(found)
        made.append(found["id"])
    db.set("MAIL_BOXES", rows)
    return done(f"{count} addresses made." if count > 1 else "", ids=made)


@routes.post("/api/mail-box")
async def change(request):
    db, data = db_of(request), await body(request)
    if data.get("delete_all") is True:
        db.set("MAIL_BOXES", [])
        return done("All addresses removed.")
    box = _box(db, data.get("id"))
    if data.get("delete") is True:
        db.set("MAIL_BOXES", [b for b in boxes(db) if b["id"] != box["id"]])
        return done("Address removed.")
    label = " ".join(str(data.get("label") or "").split())[:60]
    change_box(db, box["id"], lambda b: b.update(label=label))
    return done("Saved.")


@routes.get("/api/mail-inbox")
async def read_inbox(request):
    db = db_of(request)
    box = _box(db, request.query.get("id"))
    try:
        rows = await inbox(box)
    except (MailError, KeyError, TypeError, AttributeError) as exc:
        return fail(str(exc) if isinstance(exc, MailError) else "The mail service sent an unexpected answer", 502)
    box = _box(db, box["id"])
    rows = [dict(m, seen=m["id"] in box["seen"]) for m in rows if m["id"] not in box["hidden"]]
    change_box(db, box["id"], lambda b: b.update(unread=sum(not m["seen"] for m in rows)))
    return web.json_response({"box": _public(box), "messages": rows})


def _message_id(value):
    mid = str(value or "")
    if not ID_RULE.fullmatch(mid):
        raise web.HTTPBadRequest()
    return mid


@routes.get("/api/mail-message")
async def read_message(request):
    db = db_of(request)
    box, mid = _box(db, request.query.get("id")), _message_id(request.query.get("mid"))
    try:
        content = await message(box, mid)
    except (MailError, KeyError, TypeError, AttributeError) as exc:
        return fail(str(exc) if isinstance(exc, MailError) else "The mail service sent an unexpected answer", 502)

    def seen(b):
        if mid not in b["seen"]:
            b["seen"] = (b["seen"] + [mid])[-500:]
            b["unread"] = max(0, b.get("unread", 0) - 1)

    change_box(db, box["id"], seen)
    return web.json_response({"body": content})


@routes.post("/api/mail-delete")
async def delete_message(request):
    db, data = db_of(request), await body(request)
    box, mid = _box(db, data.get("id")), _message_id(data.get("mid"))
    try:
        await remove(box, mid)
    except (MailError, KeyError, TypeError):
        pass  # hidden here even when the service would not delete it
    change_box(db, box["id"], lambda b: b.update(hidden=(b["hidden"] + [mid])[-500:]))
    return done("Message deleted.")
