"""WebRailway: Railway Agent chat in the browser. Run one replica."""
import asyncio
import logging
import os

from aiohttp import web

import ai
import ai_api  # noqa: F401  (registers its routes on api.routes)
import api
import railway_login
import users
from store import Store


def create_app():
    app = web.Application(middlewares=[api.guard])
    app["db"] = Store()
    if app["db"].get("CODER"):
        app["db"].set("CODER", {})  # free AIs no longer touch GitHub: forget the saved token
    if app["db"].get("AI_KEYS", {}).get("github"):
        ai.set_keys(app["db"], "github", [])
    users.prepare(app["db"])
    railway_login.use(app["db"])
    app["oauth_users"] = {}
    app["signin_lock"] = asyncio.Lock()
    app.add_routes(api.routes)
    app.router.add_static("/static/", api.STATIC)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
