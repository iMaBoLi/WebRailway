"""Conversations with the Railway Agent across several accounts.

Every conversation runs on its own, so several accounts work at the same time. In
a conversation moves to another account when the current one hits a limit, and the
new agent gets the saved history and progress so it continues the unfinished work.
"""
import asyncio
import logging
import re
import time

import aiohttp

from railway import (RailwayError, agent_cents, cached_usage, environments, gql, models, projects,
                     usage, why)

log = logging.getLogger("webrailway")

AGENT_NAME = "railway-agent"  # the agent `railway agent` shares per environment
POLL_SECONDS = 3
WAIT_LIMIT = 2 * 3600  # a limit is only noticed while the task is followed
FINISHED = ("COMPLETED", "FAILED", "CANCELLED")
HANDOFF_ENTRIES = 28  # the API takes up to 32 context entries; the rest: quoted reply, checkpoint, saved text
# How much saved history a new agent session receives, in characters.
HANDOFF_LEVELS = {"full": 16000, "balanced": 6000, "minimal": 2500, "none": 0, "prompt": 0}
DEFAULTS = {"model": "", "effort": "", "handoff": "balanced", "concise": False, "note": ""}
CONCISE = ("\n\n(Keep the cost low: answer briefly, read only what is needed and do only what this "
           "request asks.)")
COST_ROWS = 300  # measured requests kept for the Accounts page
HANDOFF_ENTRY_CHARS = 2000
NOTE_CHARS = 2 * HANDOFF_ENTRY_CHARS  # the text the user saved for every new agent
NOTE_INTRO = "The user's standing instruction, to be followed in all of this work:\n"
PROJECT_NAME = "WebRailway Agent"
COOLDOWN = 6 * 3600
SHORT_COOLDOWN = 10 * 60
LIMIT_ERROR = re.compile(
    r"usage limit|hard limit|rate.?limit|limit (has been )?(reached|exceeded)|reached .{0,30}limit"
    r"|credit|quota|insufficient|payment required|billing|trial (has )?(ended|expired)|HTTP 429"
    r"|too many requests|HTTP 402", re.I)
AUTH_ERROR = re.compile(r"not authorized|unauthorized|HTTP 401", re.I)
WHO = {"user": "You", "agent": "Railway Agent", "system": "System"}
RESUME = ("Continue the unfinished request below. Another agent was stopped by a usage limit partway "
          "through it; the history and its progress are in the context. Do not start over: check what is "
          "already done (including pushed branches, pull requests and deployments) and do only what "
          "remains.\n\nThe request:\n")
CHECKPOINT = ("The user works across several accounts, and an agent can be stopped by a usage limit at any "
              "moment. Their standing request: when changing code, commit and push each finished step to a "
              "work branch (not the default branch unless asked), so another agent can continue from it.")

WORKSPACES = "query { me { workspaces { id name } } }"
CREATE_PROJECT = """mutation($input: ProjectCreateInput!) {
  projectCreate(input: $input) { id name environments { edges { node { id name canAccess } } } }
}"""
AGENTS = """query($environmentId: ID!) {
  cloudAgents(environmentId: $environmentId, mine: true) { id name createdAt }
}"""
DISPATCH = """mutation($input: CloudAgentTaskDispatchInput!) {
  cloudAgentTaskDispatch(input: $input) { taskId cloudAgentId sessionId dashboardRunUrl }
}"""
TASK = """query($cloudAgentId: String!, $sessionId: String!, $taskId: String) {
  cloudAgentTask(cloudAgentId: $cloudAgentId, sessionId: $sessionId, taskId: $taskId) {
    status text error
    pendingInteractions { requestId tool message actions }
    progress { steps tools todos }
  }
}"""
RESPOND = """mutation($input: CloudAgentTaskRespondInput!) {
  cloudAgentTaskRespond(input: $input) { taskId outcome }
}"""
CANCEL = """mutation($taskId: String!) {
  cloudAgentTaskCancel(taskId: $taskId) { taskId status }
}"""

LIVE = {}  # conversation id -> progress of the request being followed
LIVE_EVENTS = 500
_LOCKS = {}
_TASKS = {}


class LimitHit(Exception):
    def __init__(self, message, progressed=False):
        super().__init__(message)
        self.progressed = progressed  # some of the work was done, so it must be continued


# ---------------------------------------------------------------- live progress

def _new_live():
    return {"started": int(time.time()), "phase": "Preparing", "account": "", "where": "",
            "steps": 0, "tools": [], "todos": [], "text": "", "events": []}


def _event(cid, text, kind="info"):
    """One line of the activity timeline shown while a request runs."""
    live = LIVE.get(cid)
    if live is not None:
        live["events"] = (live["events"] + [{"ts": int(time.time()), "kind": kind, "text": text}])[-LIVE_EVENTS:]


def _todo_rows(todos):
    if not isinstance(todos, list):
        return [{"status": "", "text": str(todos)}] if todos else []
    return [{"status": str(t.get("status") or ""), "text": str(t.get("content") or t.get("title") or t)}
            if isinstance(t, dict) else {"status": "", "text": str(t)} for t in todos]


def _progress(cid, task):
    """Update the live view from a polled task and note what changed since the last poll."""
    live = LIVE.get(cid)
    if live is None:
        return
    progress = task.get("progress") or {}
    status = task.get("status")
    phase = {"PENDING": "Waiting to start", "RUNNING": "Working",
             "AWAITING_INPUT": "Waiting for you"}.get(status, str(status or "Working").title())
    if phase != live["phase"]:
        live["phase"] = phase
        _event(cid, phase)
    steps = progress.get("steps") or 0
    if steps > live["steps"]:
        live["steps"] = steps
        _event(cid, f"Step {steps}", "step")
    tools = [str(tool) for tool in progress.get("tools") or []]  # the ones running now
    before = list(live["tools"])
    for tool in tools:
        if tool in before:
            before.remove(tool)
        else:
            _event(cid, f"Running {tool}", "tool")
    live["tools"] = tools
    todos = _todo_rows(progress.get("todos"))
    if todos:
        old = {t["text"]: t["status"] for t in live["todos"]}
        for todo in todos:
            if todo["status"] != old.get(todo["text"]) and todo["status"] in ("in_progress", "completed"):
                label = "Finished" if todo["status"] == "completed" else "Started"
                _event(cid, f"{label}: {todo['text']}", "todo")
        live["todos"] = todos
    if task.get("text"):
        live["text"] = str(task["text"])


# ---------------------------------------------------------------- storage

def accounts(db):
    return db.get("RAILWAY_ACCOUNTS", {})


def update_account(db, name, **fields):
    rows = accounts(db)
    if name in rows:
        rows[name].update(fields)
        db.set("RAILWAY_ACCOUNTS", rows)


def chats(db):
    return db.get("RAILWAY_CHATS", [])


def chat_of(db, cid):
    return next((chat for chat in chats(db) if chat["id"] == cid), None)


def set_chat(db, cid, **fields):
    rows = chats(db)
    for chat in rows:
        if chat["id"] == cid:
            chat.update(fields)
    db.set("RAILWAY_CHATS", rows)


def new_chat(db, parent=None):
    rows = chats(db)
    cid = max([db.get("RAILWAY_LAST_ID", 0)] + [chat["id"] for chat in rows]) + 1
    previous = chat_of(db, parent) or {}  # a continuation keeps the choices of the chat it follows
    chat = {"id": cid, "title": "", "created": int(time.time()), "parent": parent, "pin": previous.get("pin"),
            "account": None, "project_id": None, "project": "", "env_id": None, "env": "",
            "agent_id": None, "session_id": None, "task_id": None, "model": "", "prefs": previous.get("prefs"), "run": None,
            "logged_task": None, "pending": [], "asked": [], "stale": False}
    db.set("RAILWAY_LAST_ID", cid)
    db.set("RAILWAY_CHATS", rows + [chat])
    return chat


def history(db, cid):
    return db.get(f"RAILWAY_LOG_{cid}", [])


def add_log(db, cid, role, text, meta=None):
    rows = history(db, cid)
    rows.append({"role": role, "text": text, "ts": int(time.time()), **({"meta": meta} if meta else {})})
    db.set(f"RAILWAY_LOG_{cid}", rows)


# ---------------------------------------------------------------- cost settings

def settings(db, cid=None):
    """The settings of one chat. Without a chat: those chosen for the next new one."""
    chat = chat_of(db, cid)
    return {**DEFAULTS, **((chat.get("prefs") if chat else db.get("RAILWAY_DRAFT")) or {})}


def save_settings(db, data, cid=None):
    """Keep the valid fields of what the browser sent, for that chat only."""
    found = settings(db, cid)
    if isinstance(data, dict):
        for key in ("model", "effort"):
            if isinstance(data.get(key), str):
                found[key] = data[key][:100]
        if data.get("handoff") in HANDOFF_LEVELS:
            found["handoff"] = data["handoff"]
        if isinstance(data.get("concise"), bool):
            found["concise"] = data["concise"]
        if isinstance(data.get("note"), str):
            found["note"] = data["note"].strip()[:NOTE_CHARS]
        if chat_of(db, cid):
            set_chat(db, cid, prefs=found)
        else:
            db.set("RAILWAY_DRAFT", found)
    return found


async def _choose_model(db, cid, account, prefs):
    """The model and effort fields of a dispatch. A new model needs a new agent session."""
    chat = chat_of(db, cid)
    if not (prefs["model"] or prefs["effort"] or (chat["session_id"] and chat.get("model"))):
        return {}
    try:
        offer = await models(account["token"], chat["project_id"], chat["env_id"])
    except (RailwayError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
        add_log(db, cid, "system", "Could not read the models, the default is used: " + why(exc))
        return {}
    by_id = {m["id"]: m for m in offer["models"]}
    model = prefs["model"] if prefs["model"] in by_id else ""
    if prefs["model"] and not model:
        add_log(db, cid, "system", f"Model {prefs['model']} is not available on this account; "
                                   "the default is used.")
    if chat["session_id"] and model != (chat.get("model") or "") and (model or not prefs["model"]):
        add_log(db, cid, "system", f"Model changed to {by_id[model]['displayName'] if model else 'the default'}"
                                   ": starting a new agent session with a handoff.")
        set_chat(db, cid, session_id=None)
        chat = chat_of(db, cid)
    fields = {"model": model} if model and not chat["session_id"] else {}
    running = chat.get("model") if chat["session_id"] else model or offer["defaultModel"]
    if prefs["effort"] and prefs["effort"] in (by_id.get(running) or {}).get("reasoningEfforts", []):
        fields["reasoningEffort"] = prefs["effort"]
    return fields


async def _model_name(account, chat, model):
    try:
        offer = await models(account["token"], chat["project_id"], chat["env_id"])
    except (RailwayError, aiohttp.ClientError, asyncio.TimeoutError):
        return model or "default model"
    wanted = model or offer["defaultModel"]
    return next((m["displayName"] for m in offer["models"] if m["id"] == wanted), wanted)


# ---------------------------------------------------------------- cost of a request

def _others_running(db, cid, name):
    return any(c["account"] == name and c["id"] != cid and c["id"] in LIVE for c in chats(db))


async def _close_run(db, cid, task):
    """Measure what the finished request cost and remember it. Returns the data shown under the answer."""
    chat = chat_of(db, cid)
    run = chat.get("run")
    if not run or run["task_id"] != chat["task_id"]:
        return None
    set_chat(db, cid, run=None)
    account = accounts(db).get(run["account"])
    cents = None
    if account and run["start"] is not None:
        for attempt in range(2):  # the usage counter can lag behind the task
            end = await agent_cents(account["token"])
            cents = end - run["start"] if end is not None else None
            if cents != 0 or attempt:
                break
            await asyncio.sleep(POLL_SECONDS)
    meta = {"account": run["account"], "model": run["model"], "effort": run["effort"],
            "seconds": int(time.time() - run["started"]),
            "steps": ((task or {}).get("progress") or {}).get("steps") or 0,
            # zero means Railway has not counted it yet, or a period reset in between
            "cents": cents if cents and cents > 0 else None,
            "shared": run["shared"] or _others_running(db, cid, run["account"])}
    db.set("RAILWAY_COSTS", (db.get("RAILWAY_COSTS", [])
                             + [{**meta, "ts": int(time.time()), "title": chat["title"]}])[-COST_ROWS:])
    return meta


# ---------------------------------------------------------------- account choice

def exhausted(account):
    """True when the saved usage says no workspace of the account can run the agent."""
    def spent(row):
        billing, used = row.get("billing") or {}, row.get("agent") or {}
        limit = used.get("hardLimitCents")
        return bool(billing.get("hasExhaustedFreePlan")
                    or (limit and (used.get("totalUsedCents") or 0) >= limit))

    rows = cached_usage(account["token"]) or []
    return bool(rows) and all(spent(row) for row in rows)


async def refresh_usage(db):
    """Load the usage of every account (cached for a few minutes) before choosing one."""
    await asyncio.gather(*(usage(a["token"]) for a in accounts(db).values()), return_exceptions=True)


def pick(db, chat, tried=()):
    """The account for the next turn, or None when no account is available.

    The account chosen for the chat comes first. Otherwise accounts are used in the
    order they were added: the first one until its limit, then the next.
    """
    rows = accounts(db)
    now = time.time()

    def usable(name):
        a = rows[name]
        return name not in tried and a.get("blocked_until", 0) <= now and not exhausted(a)

    pin = chat.get("pin")
    if pin in rows and usable(pin):
        return pin
    free = [name for name, a in rows.items() if a.get("auto", True) and usable(name)]
    if not free:
        return None
    if chat.get("account") in free:  # stay: the agent keeps its session
        return chat["account"]
    return free[0]


def block(db, name, error):
    short = bool(re.search(r"rate.?limit|429|too many", error, re.I))
    update_account(db, name, blocked_until=time.time() + (SHORT_COOLDOWN if short else COOLDOWN),
                   last_error=error[:300])


# ---------------------------------------------------------------- projects of an account

def select(db, name, project, env_name=None):
    wanted = (env_name or "production").strip().casefold()
    env = next((e for e in project["envs"] if e["name"].casefold() == wanted), None)
    if not env:
        if env_name:
            return None
        env = project["envs"][0]
    update_account(db, name, project_id=project["id"], project=project["name"],
                   env_id=env["id"], env=env["name"])
    return env


async def _create_agent_project(token):
    error = RailwayError("This account has no workspace to create a project in")
    for workspace in (await gql(token, WORKSPACES))["me"]["workspaces"]:
        try:
            project = (await gql(token, CREATE_PROJECT, {"input": {
                "name": PROJECT_NAME, "workspaceId": workspace["id"]}}))["projectCreate"]
        except RailwayError as exc:
            error = exc
            continue
        return {"id": project["id"], "name": project["name"], "envs": environments(project)}
    raise error


async def ensure_project(db, name, verify=False):
    """The account with a usable project, choosing or creating one when needed."""
    async with _LOCKS.setdefault(("project", name), asyncio.Lock()):
        account = accounts(db)[name]
        if account.get("env_id") and not verify:
            return account
        found = await projects(account["token"])
        if any(env["id"] == account.get("env_id") for p in found for env in p["envs"]):
            return account
        project = next((p for p in found if p["name"] == PROJECT_NAME), None)
        if not project and len(found) == 1:
            project = found[0]
        if not project:
            try:
                project = await _create_agent_project(account["token"])
            except RailwayError:
                if not found:
                    raise
                project = found[0]  # e.g. the plan allows no more projects
        select(db, name, project)
        return accounts(db)[name]


# ---------------------------------------------------------------- continuity

def _bind(db, cid, name, account):
    """Point the conversation at this account and project, dropping a session it cannot continue."""
    chat = chat_of(db, cid)
    moved = (chat["account"], chat["env_id"]) != (name, account["env_id"])
    if not moved and not chat.get("stale"):
        return
    if moved and chat["account"]:
        add_log(db, cid, "system", f"Moved from account {chat['account']} ({chat['project']} / {chat['env']}) "
                                   f"to account {name} ({account['project']} / {account['env']}).")
    set_chat(db, cid, account=name, project_id=account["project_id"], project=account["project"],
             env_id=account["env_id"], env=account["env"], agent_id=None, session_id=None,
             task_id=None, logged_task=None, pending=[], asked=[], stale=False, model="", run=None)


def _progress_note(account, task, tools=(), todos=None):
    """What a stopped agent had done, kept in the history for the next one. Empty if nothing."""
    progress = task.get("progress") or {}
    tools = list(tools) or progress.get("tools") or []
    todos = progress.get("todos") or todos
    parts = []
    if isinstance(todos, list) and todos:
        parts.append("Task list:\n" + "\n".join(
            f"- [{t.get('status', '?')}] {t.get('content') or t.get('title') or t}" if isinstance(t, dict)
            else f"- {t}" for t in todos))
    elif todos:
        parts.append(f"Task list: {todos}")
    if tools:
        parts.append("Latest actions: " + ", ".join(str(t) for t in tools[-20:]))
    if task.get("text"):
        parts.append("Partial answer:\n" + task["text"])
    if not parts and not progress.get("steps"):
        return ""
    head = f"Progress on account {account} before it stopped ({progress.get('steps') or 0} steps)."
    return "\n".join([head] + parts)


async def _collect(db, cid):
    """Save what happened to a request nobody was following (restart, timeout) before moving on."""
    chat = chat_of(db, cid)
    account = accounts(db).get(chat["account"])
    task_id = chat["task_id"]
    if not (account and task_id and chat["agent_id"] and chat["session_id"]) or chat["logged_task"] == task_id:
        return
    try:
        task = (await gql(account["token"], TASK, {
            "cloudAgentId": chat["agent_id"], "sessionId": chat["session_id"],
            "taskId": task_id}))["cloudAgentTask"]
    except (aiohttp.ClientError, asyncio.TimeoutError, RailwayError):
        task = None
    status = (task or {}).get("status")
    if status == "AWAITING_INPUT":
        return
    if status in FINISHED:
        add_log(db, cid, "agent" if status == "COMPLETED" else "system",
                task.get("text") or task.get("error") or status, await _close_run(db, cid, task))
        note = _progress_note(chat["account"], task) if status == "FAILED" else ""
        if note:
            add_log(db, cid, "system", note)
        set_chat(db, cid, logged_task=task_id)
    else:
        add_log(db, cid, "system", "The result of the last request is unknown; it may still be running.")


def _handoff(db, cid, resume=False):
    """Earlier turns as context entries: the original request and the newest messages."""
    rows, seen = [], set()
    chat = chat_of(db, cid)
    while chat and chat["id"] not in seen:
        seen.add(chat["id"])
        rows = history(db, chat["id"]) + rows
        chat = chat_of(db, chat.get("parent"))
    for index in range(len(rows) - 1, -1, -1):
        if rows[index]["role"] == "user":
            del rows[index]  # the request being sent is the prompt itself
            break
    if not rows:
        return []
    limit = HANDOFF_LEVELS[settings(db, cid)["handoff"]]
    if resume:  # the progress of the stopped agent must always get through
        limit = max(limit, HANDOFF_LEVELS["minimal"])
    entry_chars = min(HANDOFF_ENTRY_CHARS, max(limit // 3, 800))

    def entry(row):
        text = row["text"]
        if len(text) > entry_chars:  # keep both ends: conclusions come last
            half = entry_chars // 2
            text = text[:half] + "\n[...]\n" + text[-half:]
        return {"type": "message", "role": row["role"], "text": f"{WHO.get(row['role'], 'System')}: {text}"}

    intro = {"type": "message", "text": (
        "Handoff: you are a new agent taking over ongoing work from an earlier conversation. "
        "The messages below are its saved history, oldest first. Continue from where it stopped, "
        "do not repeat finished steps, and check the current state before changing anything. "
        "Files or services made under another account or project may not exist here.")}
    first = next((row for row in rows if row["role"] == "user"), rows[0])
    head = entry(first)
    budget, recent = limit - len(head["text"]), []
    for row in reversed(rows):
        item = entry(row)
        budget -= len(item["text"])
        if budget < 0 or len(recent) >= HANDOFF_ENTRIES - 2:
            break
        recent.append(item)
    recent.reverse()
    if not any(row is first for row in rows[len(rows) - len(recent):]):
        recent.insert(0, head)
    return [intro] + recent


# ---------------------------------------------------------------- agent turns

def spawn(db, cid, work):
    """Run a request in the background. The caller checks that the conversation is idle."""
    LIVE[cid] = _new_live()

    async def run():
        try:
            await work()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Railway request failed: %s", why(exc))
            add_log(db, cid, "system", "Error: " + why(exc))
        finally:
            LIVE.pop(cid, None)
            _TASKS.pop(cid, None)

    _TASKS[cid] = asyncio.create_task(run())


async def _find_agent(token, env_id):
    data = await gql(token, AGENTS, {"environmentId": env_id})
    found = [a for a in data["cloudAgents"] if a["name"] == AGENT_NAME]
    return min(found, key=lambda a: a["createdAt"])["id"] if found else None


async def _dispatch(account, db, cid, prompt, quoted, images=()):
    token, name = account["token"], chat_of(db, cid)["account"]
    prefs = settings(db, cid)
    note, resume = prefs["note"], prompt.startswith(RESUME)
    # "Only my saved text": a new agent gets no history, progress or checkpoint.
    only_note = prefs.get("handoff") == "prompt"
    if only_note and resume:  # moved at a limit: the saved text replaces the unfinished request
        if note:
            prompt, quoted, images = note, None, ()
            add_log(db, cid, "system", "Sending only your saved text to the new account.")
        else:
            prompt = prompt[len(RESUME):]
    context_rows = [] if only_note else _handoff(db, cid, resume=resume)
    for retry in (True, False):
        choice = await _choose_model(db, cid, account, prefs)
        chat = chat_of(db, cid)
        try:
            agent_id = chat["agent_id"] or await _find_agent(token, chat["env_id"])
            data = {"projectId": chat["project_id"], "environmentId": chat["env_id"],
                    "prompt": prompt + (CONCISE if prefs.get("concise") else ""), "interactive": True,
                    **choice}
            if images:
                data["images"] = list(images)
            if agent_id:
                data["cloudAgentId"] = agent_id
            else:
                data["agentName"] = AGENT_NAME
            context = []
            if chat["session_id"]:
                data["sessionId"] = chat["session_id"]
            else:
                data["dashboardHandoff"] = True  # code changes get their own run on the dashboard
                context = context_rows if len(context_rows) > 1 else []
                if note and note != prompt:
                    context = context + [{"type": "message", "text": NOTE_INTRO + note[i:i + HANDOFF_ENTRY_CHARS]}
                                         for i in range(0, len(note), HANDOFF_ENTRY_CHARS)]
            if quoted:
                context = context + [{"type": "message", "text": quoted}]
            if not (chat["session_id"] or only_note) and len(accounts(db)) > 1:
                context = context + [{"type": "message", "text": CHECKPOINT}]
            if context:
                data["context"] = context
            start, shared = await agent_cents(token), _others_running(db, cid, name)
            handle = (await gql(token, DISPATCH, {"input": data}))["cloudAgentTaskDispatch"]
        except RailwayError as exc:
            # A refused session or agent is replaced once; an HTTP error may have started the task.
            text = str(exc)
            if (retry and (chat["agent_id"] or chat["session_id"])
                    and "returned HTTP" not in text and not LIMIT_ERROR.search(text)):
                set_chat(db, cid, agent_id=None, session_id=None)
                continue
            raise
        if handle.get("taskId") and handle.get("cloudAgentId") and handle.get("sessionId"):
            running = chat.get("model") if chat["session_id"] else choice.get("model", "")
            open_run = chat.get("run")
            if open_run and open_run["account"] == name and open_run["start"] is not None:
                start = open_run["start"]  # the agent had asked a question; count that part too
            set_chat(db, cid, agent_id=handle["cloudAgentId"], session_id=handle["sessionId"],
                     task_id=handle["taskId"], pending=[], model=running, run={
                         "task_id": handle["taskId"], "account": name, "start": start, "shared": shared,
                         "started": int(time.time()), "effort": choice.get("reasoningEffort", ""),
                         "model": await _model_name(account, chat, running)})
        return handle


async def follow(db, token, cid, task_id, answered=()):
    """Poll a task until it finishes or needs the user. Raises LimitHit on a limit failure."""
    chat = chat_of(db, cid)
    variables = {"cloudAgentId": chat["agent_id"], "sessionId": chat["session_id"], "taskId": task_id}
    started, failures = time.monotonic(), 0
    if cid in LIVE:  # also reached from Allow/Deny and Check result, which skip _turn
        LIVE[cid].update(account=chat["account"], where=f"{chat['project']} / {chat['env']}")
    _event(cid, "Following the agent")
    tools_seen, todos = [], None
    checked = time.monotonic()
    while True:
        task, pending = None, []
        try:
            task = (await gql(token, TASK, variables))["cloudAgentTask"]
            failures = 0
        except (aiohttp.ClientError, asyncio.TimeoutError, RailwayError):
            failures += 1
            _event(cid, f"Could not read the progress, trying again ({failures}/5)", "warn")
            if failures >= 5:
                add_log(db, cid, "system", "Lost contact with Railway. Use Check result later.")
                return
        if task:
            pending = [item for item in task.get("pendingInteractions") or []
                       if item["requestId"] not in answered]
            if task["status"] in FINISHED or (task["status"] == "AWAITING_INPUT" and pending):
                break
        elapsed = int(time.monotonic() - started)
        if elapsed > WAIT_LIMIT:
            add_log(db, cid, "system", f"Still working after {WAIT_LIMIT // 60} minutes. "
                                       "Use Check result later to get the answer.")
            return
        if task:
            progress = task.get("progress") or {}
            tools = progress.get("tools") or []
            todos = progress.get("todos") or todos
            tools_seen += [tool for tool in tools if tool not in tools_seen]
            _progress(cid, task)
            run = chat_of(db, cid).get("run")
            if run and run["start"] is not None and cid in LIVE and time.monotonic() - checked > 15:
                checked = time.monotonic()
                now = await agent_cents(token)
                if now is not None and now > run["start"]:
                    LIVE[cid]["cents"] = now - run["start"]
        await asyncio.sleep(POLL_SECONDS)

    if task["status"] == "AWAITING_INPUT":
        approvals = [i for i in pending if {"ALLOW", "APPROVE"} & set(i.get("actions") or [])]
        questions = [i.get("message") or i.get("tool") or "(no description)" for i in pending]
        if approvals:
            answer = ("The agent wants your approval:\n" + "\n".join(f"- {q}" for q in questions)
                      + "\n\nUse Allow or Deny below.")
        else:
            answer = "\n".join(questions)
        if task.get("text"):
            answer = task["text"] + "\n\n" + answer
        set_chat(db, cid, pending=approvals, asked=[i["requestId"] for i in pending])
        rows = history(db, cid)
        if not rows or rows[-1]["text"] != answer:
            add_log(db, cid, "agent", answer)
        return

    if task["status"] == "COMPLETED":
        role, answer = "agent", task.get("text") or "(no response)"
    elif task.get("error") == "The task was cancelled":
        role, answer = "system", "Stopped."
    else:
        role, answer = "system", "The agent failed: " + (task.get("error") or "no reason given")
    failed = task["status"] == "FAILED"  # the next request starts a new agent with the history
    new = chat_of(db, cid).get("logged_task") != task_id
    limit = failed and bool(LIMIT_ERROR.search(task.get("error") or ""))
    meta = await _close_run(db, cid, task)
    _progress(cid, task)  # the last poll may carry new steps
    live = LIVE.get(cid)
    if live:
        meta = {**(meta or {"account": chat["account"], "model": chat.get("model") or "default model",
                            "effort": "", "seconds": int(time.time()) - live["started"],
                            "steps": live["steps"], "cents": None, "shared": False}),
                "activity": {"steps": live["steps"], "events": live["events"], "todos": live["todos"],
                             "tools": tools_seen}}
    if new and not limit:  # a limit is reported by the account switch, not as a failure
        add_log(db, cid, role, answer, meta)
    set_chat(db, cid, logged_task=task_id, pending=[], asked=[], stale=failed)
    if new and limit:
        note = _progress_note(chat["account"], task, tools_seen, todos)
        if note:
            add_log(db, cid, "system", note)
        raise LimitHit(task["error"], progressed=bool(note))


async def _turn(db, cid, name, prompt, quoted, context, images=()):
    """Send one request with one account and wait for the answer."""
    current = await ensure_project(db, name)
    await _collect(db, cid)
    _bind(db, cid, name, current)
    chat = chat_of(db, cid)
    if cid in LIVE:  # keep the timeline across an account switch
        LIVE[cid].update(phase="Sending the request", account=name,
                         where=f"{current['project']} / {current['env']}", steps=0, tools=[], todos=[], text="")
    _event(cid, f"Sending the request with account {name}")
    answered = tuple(chat.get("asked") or ())
    try:
        handle = await _dispatch(current, db, cid, prompt, context, images)
    except RailwayError as exc:
        if LIMIT_ERROR.search(str(exc)):
            raise
        fresh = await ensure_project(db, name, verify=True)
        if fresh["env_id"] == chat["env_id"]:
            raise
        _bind(db, cid, name, fresh)
        handle = await _dispatch(fresh, db, cid, prompt, context, images)
    update_account(db, name, blocked_until=0, last_error="", last_used=int(time.time()),
                   requests=accounts(db)[name].get("requests", 0) + 1)
    if handle.get("dashboardRunUrl"):
        add_log(db, cid, "agent", "This needs a code change, so Railway runs it on the agent dashboard:\n"
                + handle["dashboardRunUrl"])
        if chat_of(db, cid)["task_id"] != handle.get("taskId") or not handle.get("taskId"):
            return  # nothing to follow
    await follow(db, current["token"], cid, handle["taskId"], answered)


def _limit_reached(db, cid, name, exc):
    """Record a failed attempt. Re-raises errors that another account would not solve."""
    error = why(exc)
    if isinstance(exc, LimitHit) or LIMIT_ERROR.search(error):
        block(db, name, error)  # the full text is kept for the Accounts page
        add_log(db, cid, "system", f"Account {name} reached its usage limit.")
        _event(cid, f"Account {name} reached its usage limit", "warn")
    elif AUTH_ERROR.search(error):
        update_account(db, name, last_error=error)
        add_log(db, cid, "system", f"Account {name}: {error}")
    else:
        raise exc


async def _send(db, cid, prompt, quoted=None, context=None, tried=(), resume=False, images=()):
    """Send a request, moving to the next account at a limit until one gets through."""
    tried = list(tried)
    while True:
        await refresh_usage(db)
        name = pick(db, chat_of(db, cid), tried)
        if not name:
            add_log(db, cid, "system", "No account is available: all are at their limit or turned off.")
            return
        if tried:
            add_log(db, cid, "system", f"Switching to account {name}"
                    + (" to continue the work." if resume else "."))
        tried.append(name)
        try:
            return await _turn(db, cid, name, RESUME + (quoted or "") + prompt if resume else prompt,
                               quoted, context, images)
        except (LimitHit, RailwayError) as exc:
            _limit_reached(db, cid, name, exc)
            resume = resume or getattr(exc, "progressed", False)


async def _resume_on_limit(db, cid, work):
    """Run work on the account of the chat; at a limit another account continues the request."""
    name = chat_of(db, cid)["account"]
    try:
        await work()
    except (LimitHit, RailwayError) as exc:
        _limit_reached(db, cid, name, exc)
        # A request with attachments is kept whole: the history only has the file names.
        request = db.get(f"RAILWAY_REQUEST_{cid}") or {"prompt": next(
            (r["text"] for r in reversed(history(db, cid)) if r["role"] == "user"), None)}
        if request["prompt"]:
            await _send(db, cid, request["prompt"], tried=[name], resume=True,
                        images=request.get("images") or ())


def ask(db, cid, prompt, context=None, texts=(), images=()):
    """texts are (name, content) files sent inside the prompt, images go as attachments."""
    chat = chat_of(db, cid)
    if not chat["title"]:
        set_chat(db, cid, title=" ".join(prompt.split())[:60])
    quoted = "".join(f"> {line}\n" for line in context.split("\n")) + "\n" if context else ""
    names = [name for name, _ in texts] + [image["filename"] for image in images]
    add_log(db, cid, "user", quoted + prompt + "".join(f"\n📎 {name}" for name in names))
    for name, content in texts:
        prompt += f"\n\nAttached file {name}:\n```\n{content}\n```"
    db.set(f"RAILWAY_REQUEST_{cid}", {"prompt": quoted + prompt, "images": list(images)} if names else None)

    async def work():
        await _send(db, cid, prompt, quoted, context, images=images)

    spawn(db, cid, work)


def decide(db, cid, allow):
    chat = chat_of(db, cid)
    account = accounts(db).get(chat["account"])
    pending, task_id = chat["pending"], chat["task_id"]
    if not account or not pending:
        raise RailwayError("Nothing is waiting for approval")
    set_chat(db, cid, pending=[])

    async def work():
        for item in pending:
            actions = item.get("actions") or []
            if allow:
                action = "ALLOW" if "ALLOW" in actions else "APPROVE"
            else:
                action = "DENY" if "DENY" in actions else "DECLINE"
            await gql(account["token"], RESPOND, {"input": {
                "taskId": task_id, "requestId": item["requestId"], "action": action}})
            add_log(db, cid, "system", ("Approved: " if allow else "Rejected: ")
                    + str(item.get("message") or item.get("tool") or item["requestId"]))
        await follow(db, account["token"], cid, task_id, tuple(i["requestId"] for i in pending))

    spawn(db, cid, lambda: _resume_on_limit(db, cid, work))


async def stop(db, cid):
    chat = chat_of(db, cid)
    account = accounts(db).get((chat or {}).get("account"))
    if not account or not chat.get("task_id"):
        raise RailwayError("Nothing to stop")
    await gql(account["token"], CANCEL, {"taskId": chat["task_id"]})


def check(db, cid):
    chat = chat_of(db, cid)
    account = accounts(db).get((chat or {}).get("account"))
    if not account or not chat.get("task_id"):
        raise RailwayError("No request in this conversation yet")

    async def work():
        await follow(db, account["token"], cid, chat["task_id"])

    spawn(db, cid, lambda: _resume_on_limit(db, cid, work))
