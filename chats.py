"""Chats with the free AIs, kept apart from Railway. They have no access to any repository.

A chat does not belong to a model: whichever AI is chosen next gets the whole history.
"""
import asyncio
import re
import time

import ai
from railway import why

HISTORY_CHARS = 40_000
LIVE = {}  # chat id -> {"task", "started", "events"}
SYSTEM = "You are a helpful assistant. Answer in the user's language."


def chats(db):
    return db.get("AI_CHATS", [])


def log_of(db, cid):
    return db.get(f"AI_LOG_{cid}", [])


def add_log(db, cid, role, text, meta=None):
    row = {"role": role, "text": text, "ts": int(time.time()), **({"meta": meta} if meta else {})}
    db.set(f"AI_LOG_{cid}", log_of(db, cid) + [row])


def new_chat(db, title, pid, model):
    rows = chats(db)
    cid = max([db.get("AI_LAST_ID", 0)] + [c["id"] for c in rows]) + 1
    db.set("AI_LAST_ID", cid)
    db.set("AI_CHATS", rows + [{"id": cid, "title": title, "pid": pid, "model": model}])
    db.set(f"AI_LOG_{cid}", [])
    return cid


def choose(db, cid, pid, model):
    db.set("AI_CHATS", [{**c, "pid": pid, "model": model} if c["id"] == cid else c for c in chats(db)])


def stop(cid):
    if cid in LIVE:
        LIVE[cid]["task"].cancel()


def delete_chat(db, cid):
    stop(cid)
    db.set("AI_CHATS", [c for c in chats(db) if c["id"] != cid])
    db.set(f"AI_LOG_{cid}", [])


def history(db, cid):
    """The turns of this chat as chat messages, newest kept."""
    budget, kept = HISTORY_CHARS, []
    for row in reversed(log_of(db, cid)):
        if row["role"] == "system":
            continue
        text = row["text"][:8000]
        budget -= len(text)
        if budget < 0 and kept:
            break
        role = "assistant" if row["role"] == "agent" else "user"
        if kept and kept[0]["role"] == role:
            kept[0]["content"] = text + "\n\n" + kept[0]["content"]
        else:
            kept.insert(0, {"role": role, "content": text})
    return kept


def ask(db, cid, pid, model, prompt):
    """Start an answer in the background. The caller checks that the chat is idle."""
    add_log(db, cid, "user", prompt)
    live = LIVE[cid] = {"started": time.time(), "events": []}
    messages = [{"role": "system", "content": SYSTEM}, *history(db, cid)]
    messages[-1]["content"] = messages[-1]["content"] or prompt

    def note(text, kind="info"):
        live["events"] = (live["events"] + [{"text": text, "kind": kind}])[-12:]

    async def work():
        try:
            text, provider, used = await ai.complete(
                db, messages, note=note, only=None if pid == "auto" else pid, model=model)
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
            add_log(db, cid, "agent", text, {"name": provider["name"], "model": used,
                                             "seconds": int(time.time() - live["started"])})
        except asyncio.CancelledError:
            add_log(db, cid, "system", "Stopped.")
        except Exception as exc:
            add_log(db, cid, "system", "Error: " + why(exc))
        finally:
            LIVE.pop(cid, None)

    live["task"] = asyncio.ensure_future(work())
