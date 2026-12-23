"""Conversations with the Railway Agent across several accounts.

Every conversation runs on its own, so several accounts work at the same time. In
"auto" mode a conversation moves to another account when the current one hits a
limit, and the saved history is handed to the new agent.
"""
import asyncio
import logging
import re
import time

import aiohttp

from railway import RailwayError, cached_usage, environments, gql, projects, why

log = logging.getLogger("webrailway")

AGENT_NAME = "railway-agent"  # the agent `railway agent` shares per environment
POLL_SECONDS = 3
WAIT_LIMIT = 15 * 60
FINISHED = ("COMPLETED", "FAILED", "CANCELLED")
HANDOFF_ENTRIES = 30  # the API takes up to 32 context entries, one is kept for a quoted reply
HANDOFF_CHARS = 16000
HANDOFF_ENTRY_CHARS = 2000
PROJECT_NAME = "WebRailway Agent"
COOLDOWN = 6 * 3600
SHORT_COOLDOWN = 10 * 60
LIMIT_ERROR = re.compile(
    r"usage limit|hard limit|rate.?limit|limit (has been )?(reached|exceeded)|reached .{0,30}limit"
    r"|credit|quota|insufficient|payment required|billing|trial (has )?(ended|expired)|HTTP 429"
    r"|too many requests", re.I)
AUTH_ERROR = re.compile(r"not authorized|unauthorized|HTTP 401", re.I)
WHO = {"user": "You", "agent": "Railway Agent", "system": "System"}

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
    progress { steps tools }
  }
}"""
RESPOND = """mutation($input: CloudAgentTaskRespondInput!) {
  cloudAgentTaskRespond(input: $input) { taskId outcome }
}"""
CANCEL = """mutation($taskId: String!) {
  cloudAgentTaskCancel(taskId: $taskId) { taskId status }
}"""

LIVE = {}  # conversation id -> progress of the request being followed
_LOCKS = {}
_TASKS = {}


class LimitHit(Exception):
    pass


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
    chat = {"id": cid, "title": "", "created": int(time.time()), "parent": parent, "pin": None,
            "account": None, "project_id": None, "project": "", "env_id": None, "env": "",
            "agent_id": None, "session_id": None, "task_id": None,
            "logged_task": None, "pending": [], "asked": [], "stale": False}
    db.set("RAILWAY_LAST_ID", cid)
    db.set("RAILWAY_CHATS", rows + [chat])
    return chat


def history(db, cid):
    return db.get(f"RAILWAY_LOG_{cid}", [])


def add_log(db, cid, role, text):
    rows = history(db, cid)
    rows.append({"role": role, "text": text, "ts": int(time.time())})
    db.set(f"RAILWAY_LOG_{cid}", rows)


# ---------------------------------------------------------------- account choice

def exhausted(account):
    """True when the saved usage of the account says nothing is left."""
    rows = cached_usage(account["token"]) or []
    billing = [row["billing"] for row in rows if row.get("billing")]
    return bool(billing) and all(b.get("hasExhaustedFreePlan") for b in billing)


def _credit(account):
    rows = cached_usage(account["token"]) or []
    return sum((row.get("billing") or {}).get("remainingUsageCreditBalance") or 0 for row in rows)


def pick(db, chat, tried=()):
    """The account for the next turn, or None when no account is available."""
    rows = accounts(db)
    if chat.get("pin"):
        return chat["pin"] if chat["pin"] in rows and chat["pin"] not in tried else None
    now = time.time()
    free = [name for name, a in rows.items() if name not in tried and a.get("auto", True)
            and a.get("blocked_until", 0) <= now and not exhausted(a)]
    if not free:
        return None
    if chat.get("account") in free:  # stay: the agent keeps its session
        return chat["account"]
    running = [c["account"] for c in chats(db) if c["id"] in LIVE]
    return min(free, key=lambda name: (running.count(name), -_credit(rows[name])))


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
             task_id=None, logged_task=None, pending=[], asked=[], stale=False)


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
                task.get("text") or task.get("error") or status)
        set_chat(db, cid, logged_task=task_id)
    else:
        add_log(db, cid, "system", "The result of the last request is unknown; it may still be running.")


def _handoff(db, cid):
    """Earlier turns as context entries: the original request and the newest messages."""
    rows, seen = [], set()
    chat = chat_of(db, cid)
    while chat and chat["id"] not in seen:
        seen.add(chat["id"])
        rows = history(db, chat["id"]) + rows
        chat = chat_of(db, chat.get("parent"))
    if not rows:
        return []

    def entry(row):
        text = row["text"]
        if len(text) > HANDOFF_ENTRY_CHARS:  # keep both ends: conclusions come last
            half = HANDOFF_ENTRY_CHARS // 2
            text = text[:half] + "\n[...]\n" + text[-half:]
        return {"type": "message", "role": row["role"], "text": f"{WHO.get(row['role'], 'System')}: {text}"}

    intro = {"type": "message", "text": (
        "Handoff: you are a new agent taking over ongoing work from an earlier conversation. "
        "The messages below are its saved history, oldest first. Continue from where it stopped, "
        "do not repeat finished steps, and check the current state before changing anything. "
        "Files or services made under another account or project may not exist here.")}
    first = next((row for row in rows if row["role"] == "user"), rows[0])
    head = entry(first)
    budget, recent = HANDOFF_CHARS - len(head["text"]), []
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
    LIVE[cid] = {"text": "Thinking...", "tools": []}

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


async def _dispatch(token, db, cid, prompt, quoted):
    context_rows = _handoff(db, cid)
    for index in range(len(context_rows) - 1, 0, -1):
        if context_rows[index].get("role") == "user":
            del context_rows[index]  # the request being sent is the prompt itself
            break
    for retry in (True, False):
        chat = chat_of(db, cid)
        try:
            agent_id = chat["agent_id"] or await _find_agent(token, chat["env_id"])
            data = {"projectId": chat["project_id"], "environmentId": chat["env_id"],
                    "prompt": prompt, "interactive": True}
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
            if quoted:
                context = context + [{"type": "message", "text": quoted}]
            if context:
                data["context"] = context
            handle = (await gql(token, DISPATCH, {"input": data}))["cloudAgentTaskDispatch"]
        except RailwayError as exc:
            # A refused session or agent is replaced once; an HTTP error may have started the task.
            text = str(exc)
            if (retry and (chat["agent_id"] or chat["session_id"])
                    and "returned HTTP" not in text and not LIMIT_ERROR.search(text)):
                set_chat(db, cid, agent_id=None, session_id=None)
                continue
            raise
        if not handle.get("dashboardRunUrl"):
            set_chat(db, cid, agent_id=handle["cloudAgentId"], session_id=handle["sessionId"],
                     task_id=handle["taskId"], pending=[])
        return handle


async def follow(db, token, cid, task_id, answered=()):
    """Poll a task until it finishes or needs the user. Raises LimitHit on a limit failure."""
    chat = chat_of(db, cid)
    variables = {"cloudAgentId": chat["agent_id"], "sessionId": chat["session_id"], "taskId": task_id}
    started, failures = time.monotonic(), 0
    while True:
        task, pending = None, []
        try:
            task = (await gql(token, TASK, variables))["cloudAgentTask"]
            failures = 0
        except (aiohttp.ClientError, asyncio.TimeoutError, RailwayError):
            failures += 1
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
            tools = (task.get("progress") or {}).get("tools") or []
            LIVE[cid] = {"text": f"Working... {elapsed}s", "tools": tools[-4:]}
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
    if chat_of(db, cid).get("logged_task") != task_id:
        add_log(db, cid, role, answer)
    set_chat(db, cid, logged_task=task_id, pending=[], asked=[], stale=failed)
    if failed and LIMIT_ERROR.search(task.get("error") or ""):
        raise LimitHit(task["error"])


async def _turn(db, cid, name, prompt, quoted, context):
    """Send one request with one account and wait for the answer."""
    current = await ensure_project(db, name)
    await _collect(db, cid)
    _bind(db, cid, name, current)
    chat = chat_of(db, cid)
    LIVE[cid] = {"text": "Thinking...", "tools": []}
    answered = tuple(chat.get("asked") or ())
    try:
        handle = await _dispatch(current["token"], db, cid, prompt, context)
    except RailwayError as exc:
        if LIMIT_ERROR.search(str(exc)):
            raise
        fresh = await ensure_project(db, name, verify=True)
        if fresh["env_id"] == chat["env_id"]:
            raise
        _bind(db, cid, name, fresh)
        handle = await _dispatch(fresh["token"], db, cid, prompt, context)
    update_account(db, name, blocked_until=0, last_error="")
    if handle.get("dashboardRunUrl"):
        add_log(db, cid, "agent", "This needs a code change, so Railway runs it on the agent dashboard:\n"
                + handle["dashboardRunUrl"])
        return
    await follow(db, current["token"], cid, handle["taskId"], answered)


def ask(db, cid, prompt, context=None):
    chat = chat_of(db, cid)
    if not chat["title"]:
        set_chat(db, cid, title=" ".join(prompt.split())[:60])
    quoted = "".join(f"> {line}\n" for line in context.split("\n")) + "\n" if context else ""
    add_log(db, cid, "user", quoted + prompt)

    async def work():
        tried = []
        while True:
            chat = chat_of(db, cid)
            name = pick(db, chat, tried)
            if not name:
                add_log(db, cid, "system", "The selected account is not available." if chat.get("pin")
                        else "No account is available: all are at their limit or turned off.")
                return
            tried.append(name)
            try:
                return await _turn(db, cid, name, prompt, quoted, context)
            except (LimitHit, RailwayError) as exc:
                error = why(exc)
                limit = isinstance(exc, LimitHit) or bool(LIMIT_ERROR.search(error))
                if limit:
                    block(db, name, error)
                elif AUTH_ERROR.search(error):
                    update_account(db, name, last_error=error)
                else:
                    raise
                add_log(db, cid, "system", f"Account {name}: {error}")
                if chat.get("pin") or not pick(db, chat_of(db, cid), tried):
                    add_log(db, cid, "system", "No other account is available for this request.")
                    return
                add_log(db, cid, "system", "Switching to another account.")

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

    spawn(db, cid, work)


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

    spawn(db, cid, work)
