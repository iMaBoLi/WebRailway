"""Management routes: services, deployments, logs, variables, domains, conversations, prompts."""
import re
import time

from aiohttp import web

from core import (_accounts, _active, _body, _chat, _chats, _fail, _gql, _history, _set_chat,
                  LIVE, routes)

SERVICES = """query($id: String!, $projectId: String) {
  environment(id: $id, projectId: $projectId) { serviceInstances { edges { node {
    serviceId serviceName
    source { repo image }
    latestDeployment { id status createdAt }
    domains { serviceDomains { domain } customDomains { domain } }
  } } } }
}"""
DEPLOYMENTS = """query($input: DeploymentListInput!) {
  deployments(first: 15, input: $input) { edges { node { id status createdAt canRedeploy canRollback } } }
}"""
DEPLOY_LOGS = """query($id: String!) {
  deploymentLogs(deploymentId: $id, limit: 300) { timestamp message severity }
}"""
BUILD_LOGS = """query($id: String!) {
  buildLogs(deploymentId: $id, limit: 300) { timestamp message severity }
}"""
ACTIONS = {
    "redeploy": "mutation($id: String!) { deploymentRedeploy(id: $id) { id } }",
    "restart": "mutation($id: String!) { deploymentRestart(id: $id) }",
    "stop": "mutation($id: String!) { deploymentStop(id: $id) }",
    "rollback": "mutation($id: String!) { deploymentRollback(id: $id) }",
}
DEPLOY_LATEST = """mutation($environmentId: String!, $serviceId: String!) {
  serviceInstanceDeployV2(environmentId: $environmentId, serviceId: $serviceId)
}"""
VARIABLES = """query($projectId: String!, $environmentId: String!, $serviceId: String) {
  variables(projectId: $projectId, environmentId: $environmentId, serviceId: $serviceId, unrendered: true)
}"""
SET_VARIABLE = "mutation($input: VariableUpsertInput!) { variableUpsert(input: $input) }"
DELETE_VARIABLE = "mutation($input: VariableDeleteInput!) { variableDelete(input: $input) }"
ADD_DOMAIN = """mutation($input: ServiceDomainCreateInput!) {
  serviceDomainCreate(input: $input) { domain }
}"""
CREATE_SERVICE = "mutation($input: ServiceCreateInput!) { serviceCreate(input: $input) { id name } }"
CONNECT = """mutation($id: String!, $input: ServiceConnectInput!) {
  serviceConnect(id: $id, input: $input) { id }
}"""


def _target(request):
    """Token, project and environment of the active account."""
    _, account = _active(request.app["core"].DB)
    if not account or not account.get("env_id"):
        raise web.HTTPBadRequest(text='{"error": "Add an account and choose a project first"}',
                                 content_type="application/json")
    return account["token"], account["project_id"], account["env_id"]


def _done(note="Done."):
    return web.json_response({"note": note})


def _repo(data):
    repo = str(data.get("repo", "")).strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
    return repo if re.fullmatch(r"[\w.-]+/[\w.-]+", repo) else None


@routes.get("/api/services")
async def services(request):
    token, project, env = _target(request)
    data = await _gql(token, SERVICES, {"id": env, "projectId": project})
    return web.json_response({"services": [
        edge["node"] for edge in data["environment"]["serviceInstances"]["edges"]]})


@routes.get("/api/deployments")
async def deployments(request):
    token, project, env = _target(request)
    data = await _gql(token, DEPLOYMENTS, {"input": {
        "projectId": project, "environmentId": env, "serviceId": request.query.get("service", "")}})
    return web.json_response({"deployments": [edge["node"] for edge in data["deployments"]["edges"]]})


@routes.get("/api/logs")
async def logs(request):
    token, _, _ = _target(request)
    build = request.query.get("kind") == "build"
    data = await _gql(token, BUILD_LOGS if build else DEPLOY_LOGS, {"id": request.query.get("id", "")})
    return web.json_response({"logs": data["buildLogs" if build else "deploymentLogs"]})


@routes.post("/api/action")
async def action(request):
    token, _, env = _target(request)
    data = await _body(request)
    kind = data.get("action")
    if kind == "deploy":
        await _gql(token, DEPLOY_LATEST, {"environmentId": env, "serviceId": str(data.get("service", ""))})
    elif kind in ACTIONS:
        await _gql(token, ACTIONS[kind], {"id": str(data.get("id", ""))})
    else:
        return _fail("Unknown action")
    return _done("Request sent to Railway.")


@routes.get("/api/variables")
async def variables(request):
    token, project, env = _target(request)
    data = await _gql(token, VARIABLES, {"projectId": project, "environmentId": env,
                                         "serviceId": request.query.get("service") or None})
    return web.json_response({"variables": data["variables"]})


@routes.post("/api/variables")
async def change_variable(request):
    token, project, env = _target(request)
    data = await _body(request)
    name = str(data.get("name", "")).strip()
    if not name:
        return _fail("Enter a variable name")
    fields = {"projectId": project, "environmentId": env, "name": name,
              "serviceId": data.get("service") or None}
    if data.get("delete") is True:
        await _gql(token, DELETE_VARIABLE, {"input": fields})
        return _done(f"Deleted {name}.")
    await _gql(token, SET_VARIABLE, {"input": {**fields, "value": str(data.get("value", ""))}})
    return _done(f"Saved {name}.")


@routes.post("/api/domain")
async def domain(request):
    token, _, env = _target(request)
    data = await _body(request)
    fields = {"environmentId": env, "serviceId": str(data.get("service", ""))}
    port = str(data.get("port") or "")
    if port.isdigit():
        fields["targetPort"] = int(port)
    made = (await _gql(token, ADD_DOMAIN, {"input": fields}))["serviceDomainCreate"]
    return _done(f"Domain: {made['domain']}")


@routes.post("/api/service")
async def create_service(request):
    token, project, env = _target(request)
    data = await _body(request)
    repo = _repo(data)
    if not repo:
        return _fail("Repository must be owner/name")
    fields = {"projectId": project, "environmentId": env, "source": {"repo": repo},
              "branch": str(data.get("branch") or "main")}
    if str(data.get("name", "")).strip():
        fields["name"] = str(data["name"]).strip()
    made = (await _gql(token, CREATE_SERVICE, {"input": fields}))["serviceCreate"]
    return _done(f"Created service {made['name']}.")


@routes.post("/api/connect")
async def connect(request):
    token, _, _ = _target(request)
    data = await _body(request)
    repo = _repo(data)
    if not repo:
        return _fail("Repository must be owner/name")
    await _gql(token, CONNECT, {"id": str(data.get("service", "")),
                                "input": {"repo": repo, "branch": str(data.get("branch") or "main")}})
    return _done(f"Connected {repo}.")


# ---------------------------------------------------------------- conversations and prompts

@routes.post("/api/rename")
async def rename(request):
    db, data = request.app["core"].DB, await _body(request)
    title = " ".join(str(data.get("title", "")).split())[:80]
    if not _chat(db, data.get("id")) or not title:
        return _fail("Nothing to rename")
    _set_chat(db, data["id"], title=title)
    return _done("Renamed.")


@routes.post("/api/delete-chat")
async def delete_chat(request):
    db, data = request.app["core"].DB, await _body(request)
    chat = _chat(db, data.get("id"))
    if not chat:
        return _fail("No such conversation")
    if chat["id"] in LIVE:
        return _fail("Stop the running request first", 409)
    cid = chat["id"]
    chats = [c for c in _chats(db) if c["id"] != cid]
    for other in chats:  # keep the memory chain intact around the removed link
        if other.get("parent") == cid:
            other["parent"] = chat.get("parent")
    db.set_key("RAILWAY_CHATS", chats)
    db.set_key(f"RAILWAY_LOG_{cid}", [])
    if db.get_key("RAILWAY_CHAT") == cid:
        db.set_key("RAILWAY_CHAT", chats[-1]["id"] if chats else None)
    return _done("Deleted.")


@routes.get("/api/search")
async def search(request):
    db = request.app["core"].DB
    query = request.query.get("q", "").strip().casefold()
    hits = []
    for chat in reversed(_chats(db)) if query else []:
        for row in _history(db, chat["id"]):
            at = row["text"].casefold().find(query)
            if at >= 0:
                hits.append({"id": chat["id"], "title": chat["title"],
                             "snippet": row["text"][max(at - 40, 0):at + 80]})
                break
    return web.json_response({"hits": hits})


@routes.get("/api/markdown")
async def markdown(request):
    db = request.app["core"].DB
    chat = _chat(db, db.get_key("RAILWAY_CHAT"))
    if not chat:
        return web.Response(text="There is no history to export.", status=404)
    parts = [f"# {chat['title'] or 'Conversation'}"]
    for row in _history(db, chat["id"]):
        when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(row["ts"]))
        parts.append(f"## {row['role']} ({when} UTC)\n\n{row['text']}")
    return web.Response(text="\n\n".join(parts) + "\n", content_type="text/markdown", headers={
        "Content-Disposition": f'attachment; filename="chat-{chat["id"]}.md"'})


@routes.get("/api/prompts")
async def prompts(request):
    return web.json_response({"prompts": request.app["core"].DB.get_key("WEB_PROMPTS") or []})


@routes.post("/api/prompts")
async def change_prompts(request):
    db, data = request.app["core"].DB, await _body(request)
    rows = db.get_key("WEB_PROMPTS") or []
    text = str(data.get("text", "")).strip()[:6000]
    if not text:
        return _fail("Write the prompt first")
    rows = [row for row in rows if row != text]
    if data.get("delete") is not True:
        rows.append(text)
    db.set_key("WEB_PROMPTS", rows)
    return _done("Saved.")
