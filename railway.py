"""Railway public GraphQL API: accounts, projects and remaining usage."""
import asyncio
import os
import time

import aiohttp

API = os.getenv("RAILWAY_API", "https://backboard.railway.com/graphql/v2")

ME = "query { me { id name email } }"
PROJECTS = """query {
  me { workspaces { id name projects(first: 500) { edges { node {
    id name description deletedAt environments { edges { node { id name canAccess } } } } } } } }
  externalWorkspaces { id name projects {
    id name description deletedAt environments { edges { node { id name canAccess } } } } }
}"""
WORKSPACES = "query { me { workspaces { id name plan } } }"
BILLING = """query($id: String!) {
  workspace(workspaceId: $id) { customer {
    remainingUsageCreditBalance currentUsage isTrialing trialDaysRemaining hasExhaustedFreePlan
    billingPeriod { end }
  } }
}"""
AGENT_USAGE = """query($id: String!) {
  agentUsage(workspaceId: $id) { totalUsedCents hardLimitCents billingPeriodEnd }
}"""


class RailwayError(Exception):
    pass


def why(exc):
    return (str(exc) or type(exc).__name__)[:600]


async def gql(token, query, variables=None):
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "WebRailway"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60), headers=headers) as session:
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


def environments(project):
    return [{"id": edge["node"]["id"], "name": edge["node"]["name"]}
            for edge in project["environments"]["edges"] if edge["node"].get("canAccess", True)]


async def projects(token):
    data = await gql(token, PROJECTS)
    spaces = [(ws, [edge["node"] for edge in ws["projects"]["edges"]]) for ws in data["me"]["workspaces"]]
    spaces += [(ws, ws.get("projects") or []) for ws in data.get("externalWorkspaces") or []]
    found, seen = [], set()
    for workspace, rows in spaces:
        for project in rows:
            if project.get("deletedAt") or project["id"] in seen:
                continue
            seen.add(project["id"])
            envs = environments(project)
            if envs:
                found.append({"id": project["id"], "name": project["name"],
                              "description": project.get("description") or "",
                              "workspace": workspace["name"], "envs": envs})
    return found


_USAGE = {}  # token -> (time, rows)


def cached_usage(token):
    return (_USAGE.get(token) or (0, None))[1]


async def usage(token, fresh=False):
    """Remaining credits and agent usage of every workspace of an account."""
    when, rows = _USAGE.get(token, (0, None))
    if rows is not None and not fresh and time.time() - when < 300:
        return rows

    async def one(workspace):
        row = {"id": workspace["id"], "name": workspace["name"], "plan": workspace.get("plan"),
               "billing": None, "agent": None, "errors": []}
        for field, query, pick in (("billing", BILLING, lambda d: d["workspace"]["customer"]),
                                   ("agent", AGENT_USAGE, lambda d: d["agentUsage"])):
            try:
                row[field] = pick(await gql(token, query, {"id": workspace["id"]}))
            except (RailwayError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                row["errors"].append(why(exc))
        return row

    spaces = (await gql(token, WORKSPACES))["me"]["workspaces"]
    rows = list(await asyncio.gather(*(one(ws) for ws in spaces)))
    _USAGE[token] = (time.time(), rows)
    return rows
