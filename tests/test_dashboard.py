"""dashboard/plugin_api.py as Hermes mounts it: one copy of the package that answers for every profile."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("fastapi")

API = Path(__file__).resolve().parents[1] / "dashboard" / "plugin_api.py"


def load():
    spec = importlib.util.spec_from_file_location("hermes_dashboard_plugin_hermes_tripo", API)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Dashboard:
    """What Hermes hands ``build_router``: ``services`` belong to the profile of the current request."""

    def __init__(self, folder: Path):
        self.profile = ""
        self._services = {
            name: SimpleNamespace(
                settings={"session_limit": limit, "downloads_folder": str(folder / name / "models")},
                secrets={"TRIPO_API_KEY": f"tsk_{name}"},
                profile_home=folder / name,
            )
            for name, limit in (("home", 30), ("work", 70))
        }

    @property
    def services(self):
        return self._services[self.profile]


def test_each_request_is_answered_for_its_own_profile(tmp_path, monkeypatch):
    keys = []

    def answer(self, request, **_kw):
        keys.append(request.headers["authorization"])
        return httpx.Response(200, json={"code": 0, "data": {"balance": 5}}, request=request)

    monkeypatch.setattr(httpx.Client, "send", answer)
    api, dashboard = load(), Dashboard(tmp_path)
    api.dashboard_backend.build_router(dashboard)
    for name, limit in (("home", 30), ("work", 70), ("home", 30)):
        dashboard.profile = name
        (tmp_path / name / "tripo").mkdir(parents=True, exist_ok=True)
        (tmp_path / name / "tripo" / "history.json").write_text(
            json.dumps({"tasks": {"task_1": {"session_id": "chat", "credits": limit}}}), encoding="utf-8"
        )
        assert api.spend("chat") == {"ok": True, "session_spent": limit, "session_limit": limit}
        assert api.settings()["downloads_dir"] == str(tmp_path / name / "models")
        assert api.balance()["available"] == 5
    assert keys == ["Bearer tsk_home", "Bearer tsk_work", "Bearer tsk_home"]


def test_loading_it_again_after_an_update_takes_the_new_modules():
    first, second = load(), load()
    assert second.client is not first.client and second.viewer.settings is second.client.settings
