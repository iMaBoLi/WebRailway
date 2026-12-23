"""Agent chat core: storage, Railway API, conversations, handoff and export."""
import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import re
import sqlite3
import time
from pathlib import Path

import aiohttp
from aiohttp import web

API = "https://backboard.railway.com/graphql/v2"
AGENT_NAME = "railway-agent"  # the agent `railway agent` shares per environment
POLL_SECONDS = 3
WAIT_LIMIT = 15 * 60
FINISHED = ("COMPLETED", "FAILED", "CANCELLED")
HANDOFF_ENTRIES = 30  # the API takes up to 32 context entries, one is kept for a quoted reply
HANDOFF_CHARS = 16000
HANDOFF_ENTRY_CHARS = 2000
PROJECT_NAME = "WebRailway Agent"  # the project made when there is no obvious one to use

ME = "query { me { id name email } }"
PROJECTS = """query {
  me { workspaces { name projects(first: 500) { edges { node {
    id name deletedAt environments { edges { node { id name canAccess } } } } } } } }
  externalWorkspaces { name projects {
    id name deletedAt environments { edges { node { id name canAccess } } } } }
}"""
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

class RailwayError(Exception):
    pass


async def _gql(token, query, variables=None):
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "WebRailway"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45), headers=headers) as session:
        async with session.post(API, json={"query": query, "variables": variables or {}}) as response:
            try:
                data = await response.json(content_type=None)
            except ValueError:
                data = None
            status = response.status
    if isinstance(data, dict) and data.get("errors"):
        raise RailwayError(data["errors"][0].get("message", "Unknown API error"))
    if status >= 400 or not isinstance(data, dict):
        raise RailwayError(f"Railway API returned HTTP {status}")
    return data["data"]


def _why(exc):
    return (str(exc) or type(exc).__name__)[:600]


# ---------------------------------------------------------------- store

class Store:
    """Key/value store: PostgreSQL when DATABASE_URL is set, otherwise a SQLite file."""

    def __init__(self):
        self.url = os.getenv("DATABASE_URL")
        self.path = os.getenv("DB_PATH", "railway-web.db")
        self._run("CREATE TABLE IF NOT EXISTS railway_web (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.cache = dict(self._run("SELECT key, value FROM railway_web", fetch=True))

    def _run(self, query, args=(), fetch=False):
        if self.url:
            import psycopg2
            connection = psycopg2.connect(self.url)
            query = query.replace("?", "%s")
        else:
            connection = sqlite3.connect(self.path)
        try:
            cursor = connection.cursor()
            cursor.execute(query, args)
            rows = cursor.fetchall() if fetch else None
            connection.commit()
            return rows
        finally:
            connection.close()

    def get_key(self, key):
        value = self.cache.get(key)
        return None if value is None else json.loads(value)

    def set_key(self, key, value):
        text = json.dumps(value)
        self._run("INSERT INTO railway_web (key, value) VALUES (?, ?) "
                  "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, text))
        self.cache[key] = text


# ---------------------------------------------------------------- storage

def _accounts(db):
    return db.get_key("RAILWAY_ACCOUNTS") or {}


def _active(db):
    accounts = _accounts(db)
    name = (db.get_key("RAILWAY_ACTIVE") or {}).get("name")
    return (name, accounts[name]) if name in accounts else (None, None)


def _set_account(db, name, **fields):
    accounts = _accounts(db)
    if name in accounts:
        accounts[name].update(fields)
        db.set_key("RAILWAY_ACCOUNTS", accounts)


def _chats(db):
    return db.get_key("RAILWAY_CHATS") or []


def _chat(db, cid):
    return next((chat for chat in _chats(db) if chat["id"] == cid), None)


def _set_chat(db, cid, **fields):
    chats = _chats(db)
    for chat in chats:
        if chat["id"] == cid:
            chat.update(fields)
    db.set_key("RAILWAY_CHATS", chats)


def _new_chat(db, parent=None):
    chats = _chats(db)
    cid = max((chat["id"] for chat in chats), default=0) + 1
    chat = {"id": cid, "title": "", "created": int(time.time()), "parent": parent,
            "account": None, "project_id": None, "project": "", "env_id": None, "env": "",
            "agent_id": None, "session_id": None, "task_id": None,
            "logged_task": None, "pending": [], "asked": [], "stale": False}
    db.set_key("RAILWAY_CHATS", chats + [chat])
    db.set_key("RAILWAY_CHAT", cid)
    return chat


def _current_chat(db):
    return _chat(db, db.get_key("RAILWAY_CHAT"))


def _history(db, cid):
    return db.get_key(f"RAILWAY_LOG_{cid}") or []


def _log(db, cid, role, text):
    rows = _history(db, cid)
    rows.append({"role": role, "text": text, "ts": int(time.time())})
    db.set_key(f"RAILWAY_LOG_{cid}", rows)


# ---------------------------------------------------------------- continuity

def _bind(db, cid, name, account):
    """Point the conversation at this account and project, dropping a session it cannot continue."""
    chat = _chat(db, cid)
    moved = (chat["account"], chat["env_id"]) != (name, account["env_id"])
    if not moved and not chat.get("stale"):
        return
    if moved and chat["account"]:
        _log(db, cid, "system", f"Moved from account {chat['account']} ({chat['project']} / {chat['env']}) "
                                f"to account {name} ({account['project']} / {account['env']}).")
    _set_chat(db, cid, account=name, project_id=account["project_id"], project=account["project"],
              env_id=account["env_id"], env=account["env"], agent_id=None, session_id=None,
              task_id=None, logged_task=None, pending=[], asked=[], stale=False)


async def _collect(db, cid):
    """Save what happened to a request nobody was following (restart, timeout) before moving on."""
    chat = _chat(db, cid)
    account = _accounts(db).get(chat["account"])
    task_id = chat["task_id"]
    if not (account and task_id and chat["agent_id"] and chat["session_id"]) or chat["logged_task"] == task_id:
        return
    try:
        task = (await _gql(account["token"], TASK, {
            "cloudAgentId": chat["agent_id"], "sessionId": chat["session_id"],
            "taskId": task_id}))["cloudAgentTask"]
    except (aiohttp.ClientError, asyncio.TimeoutError, RailwayError):
        task = None
    status = (task or {}).get("status")
    if status == "AWAITING_INPUT":
        return  # the question is already in the history
    if status in FINISHED:
        _log(db, cid, "agent" if status == "COMPLETED" else "system",
             task.get("text") or task.get("error") or status)
        _set_chat(db, cid, logged_task=task_id)
    else:
        _log(db, cid, "system", "The result of the last request is unknown; it may still be running.")


def _handoff(db, cid):
    """Earlier turns as context entries: the original request and the newest messages."""
    rows, seen = [], set()
    chat = _chat(db, cid)
    while chat and chat["id"] not in seen:
        seen.add(chat["id"])
        rows = _history(db, chat["id"]) + rows
        chat = _chat(db, chat.get("parent"))
    if not rows:
        return []

    def entry(row):
        text = row["text"]
        if len(text) > HANDOFF_ENTRY_CHARS:  # keep both ends: conclusions come last
            half = HANDOFF_ENTRY_CHARS // 2
            text = text[:half] + "\n[...]\n" + text[-half:]
        return {"type": "message", "role": row["role"], "text": f"{_WHO.get(row['role'], 'System')}: {text}"}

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


def _inline(line):
    """Bold, links and code spans of an already escaped line."""
    codes = []

    def keep(match):
        codes.append(match[1])
        return f"\x00{len(codes) - 1}\x00"

    line = re.sub(r"`([^`\n]+)`", keep, line)
    line = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r'<a href="\2">\1</a>', line)
    line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
    return re.sub("\x00(\\d+)\x00", lambda m: f"<code>{codes[int(m[1])]}</code>", line)


def _markup(text, web=False):
    """The agent's Markdown as Telegram HTML, or as page HTML when ``web``."""
    out, code = [], None

    def block(lines):
        body = html.escape("\n".join(lines))
        return f'<pre dir="ltr"><code>{body}</code></pre>' if web else f"<pre>{body}</pre>"

    for line in str(text).replace("\x00", "").split("\n"):
        if line.lstrip().startswith("```"):
            if code is None:
                code = []
            else:
                out.append(block(code))
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        line = html.escape(line)
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        if heading:
            title = _inline(heading[1].replace("**", ""))
            out.append(f'<h3 dir="auto">{title}</h3>' if web else f"<b>{title}</b>")
            continue
        line = _inline(re.sub(r"^(\s*)[-*]\s+", r"\1• ", line))
        if web:
            line = f'<div class="line" dir="auto">{line}</div>' if line.strip() else '<div class="gap"></div>'
        out.append(line)
    if code is not None:
        out.append(block(code))
    return ("" if web else "\n").join(out)


# ---------------------------------------------------------------- agent turns

log = logging.getLogger("railway-web")
_LOCKS = {}
_RUNNING = set()
LIVE = {}  # conversation id -> progress of the request being followed


class App:
    def __init__(self):
        self.DB = Store()


def _lock(app, cid):
    return _LOCKS.setdefault((id(app), cid), asyncio.Lock())


def _spawn(app, cid, work):
    """Run a request in the background; one at a time per conversation."""
    async def run():
        async with _lock(app, cid):
            LIVE[cid] = {"text": "Thinking...", "tools": []}
            try:
                await work()
            except Exception as exc:
                log.warning("Railway request failed: %s", _why(exc))
                _log(app.DB, cid, "system", "Error: " + _why(exc))
            finally:
                LIVE.pop(cid, None)

    task = asyncio.create_task(run())
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)


async def _find_agent(token, env_id):
    data = await _gql(token, AGENTS, {"environmentId": env_id})
    agents = [agent for agent in data["cloudAgents"] if agent["name"] == AGENT_NAME]
    return min(agents, key=lambda agent: agent["createdAt"])["id"] if agents else None


async def _dispatch(token, db, cid, prompt, quoted):
    history = _handoff(db, cid)
    for index in range(len(history) - 1, 0, -1):
        if history[index].get("role") == "user":
            del history[index]  # the request being sent is the prompt itself
            break
    for retry in (True, False):
        chat = _chat(db, cid)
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
                context = history if len(history) > 1 else []
            if quoted:
                context = context + [{"type": "message", "text": quoted}]
            if context:
                data["context"] = context
            handle = (await _gql(token, DISPATCH, {"input": data}))["cloudAgentTaskDispatch"]
        except RailwayError as exc:
            # A refused session or agent is replaced once; an HTTP error may have started the task.
            if retry and (chat["agent_id"] or chat["session_id"]) and "returned HTTP" not in str(exc):
                _set_chat(db, cid, agent_id=None, session_id=None)
                continue
            raise
        if not handle.get("dashboardRunUrl"):
            _set_chat(db, cid, agent_id=handle["cloudAgentId"], session_id=handle["sessionId"],
                      task_id=handle["taskId"], pending=[])
        return handle


async def _follow(app, token, cid, task_id, answered=()):
    """Poll a task until it finishes or needs the user, then show the result."""
    db = app.DB
    chat = _chat(db, cid)
    variables = {"cloudAgentId": chat["agent_id"], "sessionId": chat["session_id"], "taskId": task_id}
    started, failures = time.monotonic(), 0
    while True:
        task, pending = None, []
        try:
            task = (await _gql(token, TASK, variables))["cloudAgentTask"]
            failures = 0
        except (aiohttp.ClientError, asyncio.TimeoutError, RailwayError):
            failures += 1
            if failures >= 5:
                raise
        if task:
            pending = [item for item in task.get("pendingInteractions") or []
                       if item["requestId"] not in answered]
            if task["status"] in FINISHED or (task["status"] == "AWAITING_INPUT" and pending):
                break
        elapsed = int(time.monotonic() - started)
        if elapsed > WAIT_LIMIT:
            _log(db, cid, "system", f"Still working after {WAIT_LIMIT // 60} minutes. "
                                    "Use Check result later to get the answer.")
            return
        if task:
            tools = (task.get("progress") or {}).get("tools") or []
            LIVE[cid] = {"text": f"Working... {elapsed}s", "tools": tools[-4:]}
        await asyncio.sleep(POLL_SECONDS)

    if task["status"] == "AWAITING_INPUT":
        approvals = [item for item in pending if {"ALLOW", "APPROVE"} & set(item.get("actions") or [])]
        questions = [item.get("message") or item.get("tool") or "(no description)" for item in pending]
        if approvals:
            answer = ("The agent wants your approval:\n" + "\n".join(f"- {q}" for q in questions)
                      + "\n\nUse Allow or Deny below.")
        else:
            answer = "\n".join(questions)
        if task.get("text"):
            answer = task["text"] + "\n\n" + answer
        _set_chat(db, cid, pending=approvals, asked=[item["requestId"] for item in pending])
        rows = _history(db, cid)
        if not rows or rows[-1]["text"] != answer:  # Check result may show the same question again
            _log(db, cid, "agent", answer)
        return

    if task["status"] == "COMPLETED":
        role, answer = "agent", task.get("text") or "(no response)"
    elif task.get("error") == "The task was cancelled":
        role, answer = "system", "Stopped."
    else:
        role, answer = "system", "The agent failed: " + (task.get("error") or "no reason given")
    if _chat(db, cid).get("logged_task") != task_id:
        _log(db, cid, role, answer)
    failed = task["status"] == "FAILED"  # the next request starts a new agent with the history
    _set_chat(db, cid, logged_task=task_id, pending=[], asked=[], stale=failed)


def _envs(project):
    return [{"id": edge["node"]["id"], "name": edge["node"]["name"]}
            for edge in project["environments"]["edges"] if edge["node"].get("canAccess", True)]


async def _create_project(token):
    """Create the agent's project in the first workspace that accepts it."""
    error = RailwayError("This account has no workspace to create a project in")
    for workspace in (await _gql(token, WORKSPACES))["me"]["workspaces"]:
        try:
            project = (await _gql(token, CREATE_PROJECT, {"input": {
                "name": PROJECT_NAME, "workspaceId": workspace["id"]}}))["projectCreate"]
        except RailwayError as exc:
            error = exc
            continue
        return {"id": project["id"], "name": project["name"],
                "workspace": workspace["name"], "envs": _envs(project)}
    raise error


async def _ensure_project(app, name, verify=False):
    """The account with a usable project, choosing or creating one when needed.

    ``verify`` also replaces a saved project that was deleted or is no longer accessible.
    """
    db = app.DB
    async with _LOCKS.setdefault((id(app), "project", name), asyncio.Lock()):
        account = _accounts(db)[name]
        if account.get("env_id") and not verify:
            return account
        projects = await _projects(account["token"])
        if any(env["id"] == account.get("env_id") for project in projects for env in project["envs"]):
            return account
        project = next((p for p in projects if p["name"] == PROJECT_NAME), None)
        if not project and len(projects) == 1:
            project = projects[0]
        if not project:
            try:
                project = await _create_project(account["token"])
            except RailwayError:
                if not projects:
                    raise
                project = projects[0]  # e.g. the plan allows no more projects
        _select(db, name, project)
        return _accounts(db)[name]


async def _projects(token):
    data = await _gql(token, PROJECTS)
    spaces = [(ws["name"], [edge["node"] for edge in ws["projects"]["edges"]])
              for ws in data["me"]["workspaces"]]
    spaces += [(ws["name"], ws.get("projects") or []) for ws in data.get("externalWorkspaces") or []]
    found, seen = [], set()
    for workspace, projects in spaces:
        for project in projects:
            if project.get("deletedAt") or project["id"] in seen:
                continue
            seen.add(project["id"])
            envs = _envs(project)
            if envs:
                found.append({"id": project["id"], "name": project["name"],
                              "workspace": workspace, "envs": envs})
    return found


def _select(db, name, project, env_name=None):
    wanted = (env_name or "production").strip().casefold()
    env = next((e for e in project["envs"] if e["name"].casefold() == wanted), None)
    if not env:
        if env_name:
            return None
        env = project["envs"][0]
    _set_account(db, name, project_id=project["id"], project=project["name"],
                 env_id=env["id"], env=env["name"])
    return env


# ---------------------------------------------------------------- HTML export

PAGE_STYLE = """
:root{--bg:#0b0a12;--card:#161426;--line:#2b2745;--text:#ece9fb;--muted:#9d97bd;--code:#0c0b16;--accent:#a78bfa}
:root[data-theme=light]{--bg:#f5f3ff;--card:#fff;--line:#e4defc;--text:#211c3a;--muted:#6f6990;--code:#f1eefc;--accent:#6d28d9}
*{box-sizing:border-box}
body{margin:0;color:var(--text);font:15px/1.75 Vazirmatn,Inter,"Segoe UI",Tahoma,sans-serif;background:var(--bg);
 background-image:radial-gradient(900px 500px at 15% -10%,#7c3aed38,transparent),radial-gradient(800px 500px at 100% 0,#db277726,transparent);background-attachment:fixed}
main{max-width:860px;margin:0 auto;padding:28px 16px 60px}
header{padding:24px;border-radius:22px;color:#fff;background:linear-gradient(135deg,#4c1d95,#7c3aed 55%,#db2777);box-shadow:0 18px 50px #4c1d9555}
header h1{margin:0;font-size:24px}header p{margin:6px 0 0;opacity:.88}
.bar{position:sticky;top:0;z-index:2;display:flex;gap:8px;padding:12px 0;backdrop-filter:blur(10px)}
.bar input,.bar button{font:inherit;color:var(--text);background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 14px}
.bar input{flex:1;min-width:0}.bar button{cursor:pointer}
nav{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px}
nav a{color:var(--accent);text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:3px 12px;background:var(--card)}
h2{margin:30px 0 12px;font-size:17px}h2 small{color:var(--muted);font-weight:400;margin:0 8px}
.msg{display:flex;flex-direction:column;align-items:flex-start;margin:14px 0}
.msg[hidden]{display:none}
.msg .who{font-size:12px;color:var(--muted);margin:0 8px 4px}
.bubble{max-width:88%;min-width:0;padding:12px 16px;border-radius:18px;border-top-left-radius:5px;background:var(--card);border:1px solid var(--line);overflow-wrap:anywhere}
.user{align-items:flex-end}
.user .bubble{color:#fff;border:0;border-radius:18px;border-top-right-radius:5px;background:linear-gradient(135deg,#7c3aed,#c026d3)}
.system{align-items:center}
.system .bubble{font-size:13px;color:var(--muted);border-style:dashed;border-radius:999px}
.line{white-space:pre-wrap}.gap{height:10px}
h3{margin:8px 0 4px;font-size:16px}
a{color:var(--accent)}.user a{color:#fff}
code{font-family:"JetBrains Mono",Consolas,monospace;font-size:13px;background:#8b5cf62b;padding:1px 5px;border-radius:6px}
pre{position:relative;background:var(--code);color:var(--text);border:1px solid var(--line);border-radius:12px;padding:34px 14px 12px;overflow-x:auto;text-align:left}
pre code{background:none;padding:0}
.copy{position:absolute;top:6px;right:8px;font-size:11px;color:var(--muted);background:none;border:1px solid var(--line);border-radius:8px;cursor:pointer}
footer{margin-top:36px;text-align:center;color:var(--muted);font-size:12px}
"""

PAGE_SCRIPT = """
document.querySelectorAll('time').forEach(t=>t.textContent=new Date(t.dataset.ts*1000).toLocaleString());
document.getElementById('theme').onclick=()=>{const r=document.documentElement;r.dataset.theme=r.dataset.theme==='light'?'dark':'light'};
document.getElementById('search').oninput=e=>{const q=e.target.value.toLowerCase();
document.querySelectorAll('.msg').forEach(m=>m.hidden=!m.textContent.toLowerCase().includes(q))};
document.querySelectorAll('pre').forEach(p=>{const b=document.createElement('button');b.textContent='Copy';b.className='copy';
b.onclick=()=>navigator.clipboard.writeText(p.querySelector('code').textContent).then(()=>b.textContent='Copied');p.appendChild(b)});
"""

_WHO = {"user": "You", "agent": "Railway Agent", "system": "System"}


def _page(name, conversations):
    """``conversations`` is a list of (chat, messages)."""
    total = sum(len(rows) for _, rows in conversations)
    index, body = [], []
    for chat, rows in conversations:
        title = html.escape(chat["title"] or "(empty)")
        index.append(f'<a href="#c{chat["id"]}" dir="auto">#{chat["id"]} {title}</a>')
        body.append(f'<h2 id="c{chat["id"]}" dir="auto">{title}'
                    f'<small>{html.escape(chat["project"])} · {html.escape(chat["env"])}</small></h2>')
        for row in rows:
            role = row["role"] if row["role"] in _WHO else "system"
            body.append(f'<div class="msg {role}"><div class="who">{_WHO[role]} · '
                        f'<time data-ts="{int(row["ts"])}"></time></div>'
                        f'<div class="bubble">{_markup(row["text"], web=True)}</div></div>')
    nav = f'<nav>{"".join(index)}</nav>' if len(conversations) > 1 else ""
    return ('<!doctype html><html data-theme="dark"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Railway Chat · {html.escape(name)}</title><style>{PAGE_STYLE}</style></head><body><main>'
            f'<header><h1>Railway Agent</h1><p>Account: {html.escape(name)} · '
            f'{len(conversations)} conversations · {total} messages</p></header>'
            '<div class="bar"><input id="search" type="search" placeholder="Search messages…" dir="auto">'
            f'<button id="theme" type="button">Theme</button></div>{nav}{"".join(body)}'
            f'<footer>Exported by WebRailway</footer></main><script>{PAGE_SCRIPT}</script></body></html>')


# ---------------------------------------------------------------- web API

PASSWORD = os.getenv("WEB_PASSWORD", "")
STATIC = Path(__file__).with_name("static")
COOKIE = "rw_session"
NAME_RULE = r"[A-Za-z][A-Za-z0-9_-]{0,31}"
routes = web.RouteTableDef()


def _signature():
    return hmac.new(PASSWORD.encode(), b"railway-web-session", hashlib.sha256).hexdigest()


def _fail(message, status=400):
    return web.json_response({"error": message}, status=status)


@web.middleware
async def guard(request, handler):
    if request.path.startswith("/api/"):
        # A custom header cannot be sent cross-site without a CORS preflight.
        if request.method != "GET" and request.headers.get("X-Requested-With") != "railway-web":
            return _fail("Bad request", 403)
        if request.path != "/api/signin":
            cookie = request.cookies.get(COOKIE, "")
            if not PASSWORD or not hmac.compare_digest(cookie.encode(), _signature().encode()):
                return _fail("Sign in first", 401)
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception as exc:
        log.warning("%s failed: %s", request.path, _why(exc))
        return _fail(_why(exc), 500)


async def _body(request):
    data = await request.json()
    if not isinstance(data, dict):
        raise web.HTTPBadRequest()
    return data


@routes.get("/")
async def index(request):
    return web.FileResponse(STATIC / "index.html")


@routes.get("/health")
async def health(request):
    return web.Response(text="ok")


@routes.post("/api/signin")
async def signin(request):
    if not PASSWORD:
        return _fail("WEB_PASSWORD is not set on the server", 503)
    given = str((await _body(request)).get("password", ""))
    async with request.app["signin_lock"]:  # slows down password guessing
        if not hmac.compare_digest(given.encode(), PASSWORD.encode()):
            await asyncio.sleep(1)
            return _fail("Wrong password", 401)
    response = web.json_response({"ok": True})
    secure = request.headers.get("X-Forwarded-Proto", request.scheme) == "https"
    response.set_cookie(COOKIE, _signature(), max_age=30 * 86400, httponly=True,
                        samesite="Strict", secure=secure)
    return response


@routes.post("/api/signout")
async def signout(request):
    response = web.json_response({"ok": True})
    response.del_cookie(COOKIE)
    return response


@routes.get("/api/state")
async def state(request):
    db = request.app["core"].DB
    active, _ = _active(db)
    chat = _current_chat(db)
    cid = chat["id"] if chat else None
    return web.json_response({
        "accounts": [{"name": name, "email": a["email"], "project": a.get("project"),
                      "env": a.get("env"), "project_id": a.get("project_id"),
                      "env_id": a.get("env_id")} for name, a in _accounts(db).items()],
        "active": active,
        "chats": [{"id": c["id"], "title": c["title"], "account": c["account"], "project": c["project"],
                   "env": c["env"], "count": len(_history(db, c["id"])), "busy": c["id"] in LIVE}
                  for c in _chats(db)],
        "current": None if not chat else {
            "id": cid, "title": chat["title"], "pending": bool(chat["pending"]),
            "has_task": bool(chat["task_id"]), "live": LIVE.get(cid),
            "messages": [{"role": r["role"], "ts": r["ts"], "text": r["text"],
                          "html": _markup(r["text"], web=True)} for r in _history(db, cid)]},
    })


@routes.post("/api/accounts")
async def add_account(request):
    app = request.app["core"]
    db, data = app.DB, await _body(request)
    token = str(data.get("token", "")).strip()
    wanted = str(data.get("name", "")).strip()
    if not token:
        return _fail("Enter a token")
    if wanted and not re.fullmatch(NAME_RULE, wanted):
        return _fail("The name must start with a letter and use only letters, digits, - and _.")
    try:
        me = (await _gql(token, ME))["me"]
    except Exception as exc:
        return _fail(f"Login failed: {_why(exc)}. Use an account token (no workspace selected) "
                     "from railway.com/account/tokens")
    accounts = _accounts(db)
    if wanted:
        name = wanted
    else:
        base = re.sub(r"[^A-Za-z0-9_-]", "", me["email"].split("@")[0])[:28]
        base = base if re.fullmatch(NAME_RULE, base) else "account"
        name, number = base, 2
        while name in accounts and accounts[name].get("email") != me["email"]:
            name, number = f"{base}{number}", number + 1
    old = accounts.get(name, {})
    if old.get("email") != me["email"]:
        old = {}
    accounts[name] = {**old, "token": token, "email": me["email"]}
    db.set_key("RAILWAY_ACCOUNTS", accounts)
    db.set_key("RAILWAY_ACTIVE", {"name": name})
    text = f"Logged in as {me['email']} (account: {name})."
    try:
        account = await _ensure_project(app, name, verify=True)
        text += f" Project: {account['project']} / {account['env']}."
    except Exception as exc:
        text += f" No project yet ({_why(exc)}). It is retried with your next message."
    return web.json_response({"note": text + " The agent uses your Railway Agent credits."})


@routes.post("/api/use")
async def use(request):
    db = request.app["core"].DB
    name = str((await _body(request)).get("name", ""))
    if name not in _accounts(db):
        return _fail("No such account")
    db.set_key("RAILWAY_ACTIVE", {"name": name})
    return web.json_response({"note": f"Active account: {name}"})


@routes.post("/api/remove")
async def remove(request):
    db = request.app["core"].DB
    name = str((await _body(request)).get("name", ""))
    accounts = _accounts(db)
    if accounts.pop(name, None) is None:
        return _fail("No such account")
    db.set_key("RAILWAY_ACCOUNTS", accounts)
    if (db.get_key("RAILWAY_ACTIVE") or {}).get("name") == name:
        db.set_key("RAILWAY_ACTIVE", {"name": next(iter(accounts), None)})
    return web.json_response({"note": f"Removed {name}. Its chat history is kept."})


@routes.get("/api/projects")
async def projects_list(request):
    db = request.app["core"].DB
    name, account = _active(db)
    if not account:
        return _fail("Add a Railway account first")
    projects = await _projects(account["token"])
    _set_account(db, name, listing=projects)
    return web.json_response({"projects": projects})


@routes.post("/api/project")
async def project_select(request):
    db, data = request.app["core"].DB, await _body(request)
    name, account = _active(db)
    project = next((p for p in (account or {}).get("listing") or [] if p["id"] == data.get("id")), None)
    if not project:
        return _fail("Reload the project list")
    env = _select(db, name, project, str(data.get("env") or "") or None)
    if not env:
        return _fail("That environment is not in this project")
    return web.json_response({"note": f"Project: {project['name']} / {env['name']}"})


@routes.post("/api/ask")
async def ask(request):
    app = request.app["core"]
    db, data = app.DB, await _body(request)
    prompt = str(data.get("text", "")).strip()
    context = str(data.get("quote") or "")[:6000] or None
    if not prompt and context:
        prompt, context = context, None
    if not prompt:
        return _fail("Write a message")
    name, account = _active(db)
    if not account:
        return _fail("Add a Railway account first")
    cid = (_current_chat(db) or _new_chat(db))["id"]
    if cid in LIVE:
        return _fail("Wait for the current answer, or stop it", 409)
    LIVE[cid] = {"text": "Thinking...", "tools": []}
    quoted = "".join(f"> {line}\n" for line in context.split("\n")) + "\n" if context else ""

    async def work():
        current = await _ensure_project(app, name)
        await _collect(db, cid)
        _bind(db, cid, name, current)
        chat = _chat(db, cid)
        if not chat["title"]:
            _set_chat(db, cid, title=" ".join(prompt.split())[:60])
        _log(db, cid, "user", quoted + prompt)
        answered = tuple(chat.get("asked") or ())
        try:
            handle = await _dispatch(current["token"], db, cid, prompt, context)
        except RailwayError:
            fresh = await _ensure_project(app, name, verify=True)
            if fresh["env_id"] == chat["env_id"]:
                raise
            _bind(db, cid, name, fresh)
            handle = await _dispatch(fresh["token"], db, cid, prompt, context)
        if handle.get("dashboardRunUrl"):
            _log(db, cid, "agent", "This needs a code change, so Railway runs it on the agent dashboard:\n"
                 + handle["dashboardRunUrl"])
            return
        await _follow(app, current["token"], cid, handle["taskId"], answered)

    _spawn(app, cid, work)
    return web.json_response({"ok": True})


@routes.post("/api/new")
async def new_chat(request):
    db = request.app["core"].DB
    clean = bool((await _body(request)).get("clean"))
    previous = _current_chat(db)
    parent = None
    if previous and not clean:
        # An empty conversation has nothing to pass on, so link to what it was linked to.
        parent = previous["id"] if _history(db, previous["id"]) else previous.get("parent")
    chat = _new_chat(db, parent)
    memory = " It remembers the earlier work." if parent else ""
    return web.json_response({"note": f"Conversation #{chat['id']} started.{memory}"})


@routes.post("/api/open")
async def open_chat(request):
    db = request.app["core"].DB
    chat = _chat(db, (await _body(request)).get("id"))
    if not chat:
        return _fail("No such conversation")
    db.set_key("RAILWAY_CHAT", chat["id"])
    name, _ = _active(db)
    if name and chat["account"] == name:
        _set_account(db, name, project_id=chat["project_id"], project=chat["project"],
                     env_id=chat["env_id"], env=chat["env"])
    return web.json_response({"ok": True})


def _current(db):
    """The current conversation and the account that owns its running request."""
    chat = _current_chat(db)
    return (_accounts(db).get(chat["account"]) if chat else None), chat


@routes.post("/api/decide")
async def decide(request):
    app = request.app["core"]
    db = app.DB
    allow = (await _body(request)).get("allow") is True
    account, chat = _current(db)
    pending = (chat or {}).get("pending") or []
    if not account or not pending:
        return _fail("Nothing is waiting for approval")
    cid, task_id = chat["id"], chat["task_id"]
    _set_chat(db, cid, pending=[])

    async def work():
        for item in pending:
            actions = item.get("actions") or []
            if allow:
                action = "ALLOW" if "ALLOW" in actions else "APPROVE"
            else:
                action = "DENY" if "DENY" in actions else "DECLINE"
            await _gql(account["token"], RESPOND, {"input": {
                "taskId": task_id, "requestId": item["requestId"], "action": action}})
            _log(db, cid, "system", ("Approved: " if allow else "Rejected: ")
                 + str(item.get("message") or item.get("tool") or item["requestId"]))
        await _follow(app, account["token"], cid, task_id,
                      tuple(item["requestId"] for item in pending))

    _spawn(app, cid, work)
    return web.json_response({"ok": True})


@routes.post("/api/stop")
async def stop(request):
    account, chat = _current(request.app["core"].DB)
    if not account or not chat.get("task_id"):
        return _fail("Nothing to stop")
    await _gql(account["token"], CANCEL, {"taskId": chat["task_id"]})
    return web.json_response({"note": "Stop requested."})


@routes.post("/api/last")
async def last(request):
    app = request.app["core"]
    account, chat = _current(app.DB)
    if not account or not chat.get("task_id"):
        return _fail("No request in this conversation yet")
    if chat["id"] in LIVE:
        return _fail("Already following the request", 409)

    async def work():
        await _follow(app, account["token"], chat["id"], chat["task_id"])

    _spawn(app, chat["id"], work)
    return web.json_response({"ok": True})


@routes.get("/api/export")
async def export(request):
    db = request.app["core"].DB
    chat = _current_chat(db)
    name = _active(db)[0] or "history"
    chats = _chats(db) if request.query.get("all") else ([chat] if chat else [])
    conversations = [(item, _history(db, item["id"])) for item in chats]
    conversations = [pair for pair in conversations if pair[1]]
    if not conversations:
        return web.Response(text="There is no history to export.", status=404)
    filename = f"Railway-Chat-{name}-{int(time.time())}.html"
    return web.Response(text=_page(name, conversations), content_type="text/html",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def create_app():
    app = web.Application(middlewares=[guard])
    app["core"] = App()
    app["signin_lock"] = asyncio.Lock()
    app.add_routes(routes)
    app.router.add_static("/static/", STATIC)
    return app
