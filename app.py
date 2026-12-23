"""WebRailway: Railway Agent chat and project management in the browser. Run one replica."""
import logging
import os

from aiohttp import web

import core
import manage  # noqa: F401  (registers its routes on core.routes)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(core.create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
