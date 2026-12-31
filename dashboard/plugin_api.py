"""Routes for the Desktop viewer, library and status-bar chip under /api/plugins/hermes-tripo/.

Every answer is HTTP 200 JSON, ``{"ok": true, ...}`` or ``{"ok": false, "error": ...}``, so the
viewer handles failures in one place. Handlers are plain ``def``: FastAPI runs them in its
threadpool, which keeps the blocking Tripo calls off the event loop.
"""

import importlib
import importlib.util
import sys
from pathlib import Path

from fastapi import APIRouter

# Load the plugin package under a private name: the agent loader's module name is its own business.
# Hermes runs this file again after an update, so the previous version's modules go first.
_ROOT = Path(__file__).resolve().parents[1]
_NAME = "_hermes_tripo_http"
for _old in [name for name in sys.modules if name == _NAME or name.startswith(_NAME + ".")]:
    del sys.modules[_old]
_spec = importlib.util.spec_from_file_location(
    _NAME, _ROOT / "__init__.py", submodule_search_locations=[str(_ROOT)]
)
_module = importlib.util.module_from_spec(_spec)
sys.modules[_NAME] = _module
_spec.loader.exec_module(_module)
client = importlib.import_module(_NAME + ".client")
viewer = importlib.import_module(_NAME + ".viewer")

routes = APIRouter()


class _Backend:
    """Hermes mounts the router ``build_router`` returns."""

    def build_router(self, dashboard):
        # The package's setup never runs in this copy. ``dashboard.services`` belong to the profile of
        # the request being answered, so they are looked up on every use.
        client.settings.bind(lambda: dashboard.services)
        return routes


dashboard_backend = _Backend()


def _answer(work):
    try:
        with client.Client() as tripo:
            return {"ok": True, **work(tripo)}
    except client.TripoError as exc:
        return {"ok": False, "error": str(exc), "status": exc.status}


def _local(work):
    """Same answer shape, for routes that never talk to Tripo (and so need no API key)."""
    try:
        return {"ok": True, **work()}
    except client.TripoError as exc:
        return {"ok": False, "error": str(exc), "status": exc.status}


@routes.get("/task/{task_id}")
def task(task_id: str):
    return _answer(lambda tripo: viewer.task_state(tripo, task_id))


@routes.get("/model/{task_id}")
def model(task_id: str, chunk: int = 0):
    return _answer(lambda tripo: viewer.model_chunk(tripo, task_id, chunk))


@routes.get("/preview/{task_id}")
def preview(task_id: str):
    return _answer(lambda tripo: viewer.preview(tripo, task_id))


@routes.post("/save/{task_id}")
def save(task_id: str, body: dict | None = None):
    name = (body or {}).get("name") if isinstance(body, dict) else ""
    return _answer(lambda tripo: viewer.save_original(tripo, task_id, name if isinstance(name, str) else ""))


@routes.get("/library")
def library():
    return _answer(viewer.library)


@routes.get("/history/{task_id}")
def provenance(task_id: str):
    return _local(lambda: viewer.provenance(task_id))


@routes.get("/local")
def local_models():
    return _local(viewer.local_models)


@routes.get("/local/model")
def local_model(path: str = "", chunk: int = 0):
    return _local(lambda: viewer.local_chunk(path, chunk))


@routes.get("/balance")
def balance():
    return _answer(viewer.balance)


@routes.get("/spend")
def spend(session: str = ""):
    return _local(lambda: viewer.spend(session))


@routes.get("/settings")
def settings():
    return _local(viewer.preferences)
