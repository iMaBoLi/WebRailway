"""Routes for the free AIs: chats, providers, keys and usage."""
import re
import time

from aiohttp import web

import ai
import chats
import render
from api import body, db_of, done, fail, routes
from railway import why


def _provider(db, pid):
    return next((p for p in ai.providers(db) if p["id"] == pid), None)


@routes.get("/api/ais")
async def ais(request):
    db = db_of(request)
    state, now, rows = db.get("AI_STATE", {}), time.time(), []
    usage = db.get("AI_USAGE", {})
    today = ai.today()
    for p in ai.providers(db):
        cfg, used = ai.config(db, p["id"]), state.get(p["id"], {})
        keys = [{"id": k["id"], "tail": k["key"][-4:], "label": k.get("label", ""),
                 "requests": k.get("requests", 0), "tokens": k.get("tokens", 0),
                 "blocked_until": k["blocked_until"], "error": k["error"]} for k in ai.keys(db, p["id"])]
        slots = [used] if p["keyless"] else keys
        fresh = usage.get(today, {}).get(p["id"], {})
        rows.append({"id": p["id"], "name": p["name"], "keyless": p["keyless"], "limit": p["limit"],
                     "url": p["url"], "custom": p["id"].startswith("custom-"), "enabled": cfg["enabled"],
                     "model": cfg["model"] or p["model"], "keys": keys,
                     "ready": sum(s.get("blocked_until", 0) <= now for s in slots), "slots": len(slots),
                     "requests": fresh.get("requests", 0), "tokens": fresh.get("tokens", 0),
                     "remaining": used.get("remaining", {}) if used.get("day") == today else {},
                     "blocked_until": used.get("blocked_until", 0), "error": used.get("error", "")})
    return web.json_response({"providers": rows, "usage": usage, "today": today})


@routes.post("/api/ai")
async def change_ai(request):
    db, data = db_of(request), await body(request)
    p = _provider(db, data.get("id"))
    if not p:
        return fail("No such provider")
    pid = p["id"]
    if data.get("delete") is True and pid.startswith("custom-"):
        db.set("AI_CUSTOM", [c for c in db.get("AI_CUSTOM", []) if c["id"] != pid])
        ai.set_keys(db, pid, [])
        return done("Removed.")
    if "enabled" in data:
        ai.set_config(db, pid, enabled=data["enabled"] is True)
    if "model" in data:
        ai.set_config(db, pid, model=str(data["model"]).strip()[:150])
        ai.unblock(db, pid)
    if data.get("add"):
        label = " ".join(str(data.get("label", "")).split())[:60]
        return done(f"Added {ai.add_keys(db, pid, str(data['add']), label)} key(s).")
    if data.get("remove"):
        ai.set_keys(db, pid, [k for k in ai.keys(db, pid) if k["id"] != data["remove"]])
    if data.get("unblock") is True:
        ai.unblock(db, pid)
    return done("Saved.")


@routes.post("/api/ai-custom")
async def add_custom(request):
    db, data = db_of(request), await body(request)
    name = " ".join(str(data.get("name", "")).split())[:40]
    base = str(data.get("base", "")).strip().rstrip("/").removesuffix("/chat/completions")
    if not name or not re.match(r"https://\S+$", base) or not str(data.get("key", "")).strip():
        return fail("Enter a name, an https base URL and a key")
    pid = f"custom-{int(time.time() * 1000)}"
    db.set("AI_CUSTOM", db.get("AI_CUSTOM", []) + [{"id": pid, "name": name, "base": base}])
    ai.add_keys(db, pid, str(data["key"]))
    return done(f"Added {name}.")


@routes.get("/api/ai-models")
async def ai_models(request):
    db = db_of(request)
    p = _provider(db, request.query.get("id"))
    if not p:
        return fail("No such provider")
    try:
        return web.json_response({"models": await ai.list_models(db, p)})
    except Exception as exc:
        return fail(f"Could not list the models: {why(exc)}")


def _chat(db, cid):
    return next((c for c in chats.chats(db) if c["id"] == cid), None)


@routes.get("/api/ai-chat")
async def ai_chat(request):
    db = db_of(request)
    cid = int(request.query["id"]) if request.query.get("id", "").isdigit() else 0
    rows = [{"id": c["id"], "title": c["title"], "pid": c.get("pid", "auto"), "model": c.get("model", ""),
             "busy": c["id"] in chats.LIVE} for c in chats.chats(db)]
    found = next((c for c in rows if c["id"] == cid), None)
    live = chats.LIVE.get(cid) if found else None
    return web.json_response({
        "chats": rows, "id": cid if found else None,
        "messages": [{"role": r["role"], "text": r["text"], "ts": r["ts"], "meta": r.get("meta"),
                      "html": render.markup(r["text"])} for r in chats.log_of(db, cid)] if found else [],
        "live": live and {"seconds": int(time.time() - live["started"]), "events": live["events"]}})


@routes.post("/api/ai-ask")
async def ai_ask(request):
    db, data = db_of(request), await body(request)
    pid, text = str(data.get("pid", "")), str(data.get("text", "")).strip()[:60_000]
    model = str(data.get("model", "")).strip()[:150] if pid != "auto" else ""
    if pid != "auto" and not _provider(db, pid):
        return fail("No such AI")
    if not text:
        return fail("Write a message")
    chat = _chat(db, data.get("chat"))
    if chat and chat["id"] in chats.LIVE:
        return fail("Wait for the current answer, or stop it", 409)
    if chat:
        cid = chat["id"]
        chats.choose(db, cid, pid, model)
    else:
        cid = chats.new_chat(db, " ".join(text.split())[:60], pid, model)
    chats.ask(db, cid, pid, model, text)
    return done("", chat=cid)


@routes.post("/api/ai-stop")
async def ai_stop(request):
    chats.stop((await body(request)).get("chat"))
    return done()


@routes.post("/api/ai-delete")
async def ai_delete(request):
    chats.delete_chat(db_of(request), (await body(request)).get("chat"))
    return done("Deleted.")
