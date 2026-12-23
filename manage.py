"""Projects and services: create, deploy, logs, variables, domains."""
import json
import re

from aiohttp import web

import agent
import railway
from api import body, db_of, done, fail, routes
from railway import RailwayError, gql, why

DATABASES = {  # template code -> (service name, variable the app gets)
    "postgres": ("Postgres", "DATABASE_URL"), "redis": ("Redis", "REDIS_URL"),
    "mysql": ("MySQL", "MYSQL_URL"), "mongo": ("MongoDB", "MONGO_URL"),
}
TEMPLATE = "query($code: String!) { template(code: $code) { id serializedConfig } }"
DEPLOY_TEMPLATE = """mutation($input: TemplateDeployV2Input!) {
  templateDeployV2(input: $input) { projectId }
}"""
CREATE_PROJECT = """mutation($input: ProjectCreateInput!) {
  projectCreate(input: $input) { id name environments { edges { node { id name canAccess } } } }
}"""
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
DEPLOY_LOGS = "query($id: String!) { deploymentLogs(deploymentId: $id, limit: 300) { timestamp message } }"
BUILD_LOGS = "query($id: String!) { buildLogs(deploymentId: $id, limit: 300) { timestamp message } }"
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
ADD_DOMAIN = "mutation($input: ServiceDomainCreateInput!) { serviceDomainCreate(input: $input) { domain } }"
CREATE_SERVICE = "mutation($input: ServiceCreateInput!) { serviceCreate(input: $input) { id name } }"
ROOT_DIRECTORY = """mutation($environmentId: String, $serviceId: String!, $input: ServiceInstanceUpdateInput!) {
  serviceInstanceUpdate(environmentId: $environmentId, serviceId: $serviceId, input: $input)
}"""
CONNECT = "mutation($id: String!, $input: ServiceConnectInput!) { serviceConnect(id: $id, input: $input) { id } }"


def _token(request, data):
    account = agent.accounts(db_of(request)).get(data.get("account"))
    if not account:
        raise RailwayError("Choose an account")
    return account["token"]


def _repo(value):
    repo = str(value or "").strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
    return repo if re.fullmatch(r"[\w.-]+/[\w.-]+", repo) else None


def _variables(text):
    found = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Za-z_]\w*", name.strip()):
            raise RailwayError(f"Variables must be NAME=value lines: {line[:40]}")
        found[name.strip()] = value.strip()
    return found


@routes.get("/api/projects")
async def projects_list(request):
    token = _token(request, request.query)
    return web.json_response({"projects": await railway.projects(token)})


@routes.get("/api/workspaces")
async def workspaces(request):
    token = _token(request, request.query)
    data = await gql(token, railway.WORKSPACES)
    return web.json_response({"workspaces": data["me"]["workspaces"]})


@routes.post("/api/agent-project")
async def agent_project(request):
    db, data = db_of(request), await body(request)
    _token(request, data)
    found = await railway.projects(agent.accounts(db)[data["account"]]["token"])
    project = next((p for p in found if p["id"] == data.get("project")), None)
    if not project or not agent.select(db, data["account"], project, data.get("env_name")):
        return fail("Project or environment not found")
    return done(f"The agent of {data['account']} now works in {project['name']}.")


@routes.post("/api/create-project")
async def create_project(request):
    """Create a project step by step and report what worked."""
    data = await body(request)
    token = _token(request, data)
    name = str(data.get("name", "")).strip()
    if not name:
        return fail("Name the project")
    repo = _repo(data.get("repo"))
    if str(data.get("repo") or "").strip() and not repo:
        return fail("Repository must be owner/name")
    variables = _variables(data.get("variables"))
    databases = [code for code in data.get("databases") or [] if code in DATABASES]
    fields = {"name": name, "defaultEnvironmentName": str(data.get("env_name") or "production").strip(),
              "isPublic": data.get("public") is True, "prDeploys": data.get("pr_deploys") is True}
    if data.get("description"):
        fields["description"] = str(data["description"])[:500]
    if data.get("workspace"):
        fields["workspaceId"] = data["workspace"]
    project = (await gql(token, CREATE_PROJECT, {"input": fields}))["projectCreate"]
    env = railway.environments(project)[0]
    steps = [{"step": f"Project {project['name']}", "error": ""}]

    async def step(label, work):
        try:
            result = await work
        except Exception as exc:
            steps.append({"step": label, "error": why(exc)})
            return None
        steps.append({"step": label, "error": ""})
        return result

    async def database(code):
        template = (await gql(token, TEMPLATE, {"code": code}))["template"]
        config = template["serializedConfig"]
        options = {"templateId": template["id"], "projectId": project["id"], "environmentId": env["id"],
                   "serializedConfig": json.loads(config) if isinstance(config, str) else config}
        if data.get("workspace"):
            options["workspaceId"] = data["workspace"]
        await gql(token, DEPLOY_TEMPLATE, {"input": options})
        return True

    for code in databases:
        service, variable = DATABASES[code]
        if await step(f"Database {service}", database(code)) and repo:
            variables.setdefault(variable, "${{%s.%s}}" % (service, variable))

    if repo:
        made = await step(f"Service from {repo}", gql(token, CREATE_SERVICE, {"input": {
            "projectId": project["id"], "environmentId": env["id"], "source": {"repo": repo},
            "branch": str(data.get("branch") or "main").strip(), "variables": variables}}))
        if made:
            service = made["serviceCreate"]["id"]
            root = str(data.get("root") or "").strip()
            if root:
                if await step(f"Root directory {root}", gql(token, ROOT_DIRECTORY, {
                        "environmentId": env["id"], "serviceId": service,
                        "input": {"rootDirectory": root}})):
                    await step("Deploy with the root directory", gql(token, DEPLOY_LATEST, {
                        "environmentId": env["id"], "serviceId": service}))
            if data.get("domain") is True:
                target = {"environmentId": env["id"], "serviceId": service}
                if str(data.get("port") or "").isdigit():
                    target["targetPort"] = int(data["port"])
                domain = await step("Public domain", gql(token, ADD_DOMAIN, {"input": target}))
                if domain:
                    steps[-1]["step"] += f": {domain['serviceDomainCreate']['domain']}"
    return web.json_response({"project": {"id": project["id"], "name": project["name"], "env": env},
                              "steps": steps})


@routes.get("/api/services")
async def services(request):
    q = request.query
    data = await gql(_token(request, q), SERVICES, {"id": q.get("env"), "projectId": q.get("project")})
    return web.json_response({"services": [
        edge["node"] for edge in data["environment"]["serviceInstances"]["edges"]]})


@routes.get("/api/deployments")
async def deployments(request):
    q = request.query
    data = await gql(_token(request, q), DEPLOYMENTS, {"input": {
        "projectId": q.get("project"), "environmentId": q.get("env"), "serviceId": q.get("service")}})
    return web.json_response({"deployments": [edge["node"] for edge in data["deployments"]["edges"]]})


@routes.get("/api/logs")
async def logs(request):
    q = request.query
    build = q.get("kind") == "build"
    data = await gql(_token(request, q), BUILD_LOGS if build else DEPLOY_LOGS, {"id": q.get("id")})
    return web.json_response({"logs": data["buildLogs" if build else "deploymentLogs"]})


@routes.post("/api/action")
async def action(request):
    data = await body(request)
    token, kind = _token(request, data), data.get("action")
    if kind == "deploy":
        await gql(token, DEPLOY_LATEST, {"environmentId": data.get("env"), "serviceId": data.get("service")})
    elif kind in ACTIONS:
        await gql(token, ACTIONS[kind], {"id": data.get("id")})
    else:
        return fail("Unknown action")
    return done("Request sent to Railway.")


@routes.get("/api/variables")
async def variables_list(request):
    q = request.query
    data = await gql(_token(request, q), VARIABLES, {
        "projectId": q.get("project"), "environmentId": q.get("env"), "serviceId": q.get("service") or None})
    return web.json_response({"variables": data["variables"]})


@routes.post("/api/variables")
async def change_variable(request):
    data = await body(request)
    token = _token(request, data)
    name = str(data.get("name", "")).strip()
    if not name:
        return fail("Enter a variable name")
    fields = {"projectId": data.get("project"), "environmentId": data.get("env"), "name": name,
              "serviceId": data.get("service") or None}
    if data.get("delete") is True:
        await gql(token, DELETE_VARIABLE, {"input": fields})
        return done(f"Deleted {name}.")
    await gql(token, SET_VARIABLE, {"input": {**fields, "value": str(data.get("value", ""))}})
    return done(f"Saved {name}.")


@routes.post("/api/domain")
async def domain(request):
    data = await body(request)
    fields = {"environmentId": data.get("env"), "serviceId": data.get("service")}
    if str(data.get("port") or "").isdigit():
        fields["targetPort"] = int(data["port"])
    made = await gql(_token(request, data), ADD_DOMAIN, {"input": fields})
    return done(f"Domain: {made['serviceDomainCreate']['domain']}")


@routes.post("/api/service")
async def create_service(request):
    data = await body(request)
    repo = _repo(data.get("repo"))
    if not repo:
        return fail("Repository must be owner/name")
    made = await gql(_token(request, data), CREATE_SERVICE, {"input": {
        "projectId": data.get("project"), "environmentId": data.get("env"), "source": {"repo": repo},
        "branch": str(data.get("branch") or "main")}})
    return done(f"Created service {made['serviceCreate']['name']}.")


@routes.post("/api/connect")
async def connect(request):
    data = await body(request)
    repo = _repo(data.get("repo"))
    if not repo:
        return fail("Repository must be owner/name")
    await gql(_token(request, data), CONNECT, {"id": data.get("service"), "input": {
        "repo": repo, "branch": str(data.get("branch") or "main")}})
    return done(f"Connected {repo}.")
