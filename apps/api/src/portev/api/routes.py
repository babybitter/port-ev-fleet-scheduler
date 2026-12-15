"""The routes of the API, gathered in one place.

A module that adds routes adds its router to ``api_router``: they then sit under
``/api/v1``, the versioned API, and appear in the OpenAPI document. The health
routes and the WebSocket are mounted by the application factory where they are,
because the container stack and the proxy reach them there.
"""

from fastapi import APIRouter

from portev.api.charging import charging_router
from portev.api.commands import commands_router
from portev.api.configs import configs_router
from portev.api.evaluations import evaluations_router
from portev.api.read_models import read_models_router
from portev.api.runs import runs_router
from portev.api.session import session_router

API_PREFIX = "/api/v1"

api_router = APIRouter(prefix=API_PREFIX)
api_router.include_router(session_router)
api_router.include_router(runs_router)
api_router.include_router(read_models_router)
api_router.include_router(configs_router)
api_router.include_router(evaluations_router)
api_router.include_router(commands_router)
api_router.include_router(charging_router)
