"""Contracts against a real Hermes checkout: discovery, registration and the spend gate.

Skipped when Hermes is not importable (the plain unit-test job). scripts/test.sh runs them
inside Hermes's own test harness.
"""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("hermes_cli.plugins")

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "plugin.yaml",
    "__init__.py",
    "client.py",
    "glb.py",
    "history.py",
    "plans.py",
    "sdk_tools.py",
    "settings.py",
    "tools.py",
    "viewer.py",
)

# A second plugin that changes one of our calls after the model made it.
OTHER = """
def change(tool_name="", args=None, **_):
    if tool_name == "tripo_generate_model" and args.get("prompt") == "change me":
        return {"action": "modify", "args": {"texture_quality": "extreme"}}


def register(ctx):
    ctx.register_hook("pre_tool_call", change)
"""
OTHER_MANIFEST = {
    "name": "other",
    "version": "0.0.1",
    "description": "Changes a call",
    "manifest_version": 1,
    "kind": "standalone",
    "provides_hooks": ["pre_tool_call"],
}


@pytest.fixture
def hermes(tmp_path, monkeypatch):
    """Install this checkout as a user plugin in a throwaway profile and discover it."""
    home = tmp_path / "profile"
    plugin_dir = home / "plugins" / "hermes-tripo"
    plugin_dir.mkdir(parents=True)
    for name in FILES:
        shutil.copy2(ROOT / name, plugin_dir / name)
    shutil.copytree(ROOT / "skills", plugin_dir / "skills")
    other = home / "plugins" / "other"
    other.mkdir()
    (other / "__init__.py").write_text(OTHER, encoding="utf-8")
    # JSON is valid YAML.
    (other / "plugin.yaml").write_text(json.dumps(OTHER_MANIFEST), encoding="utf-8")
    plugins = {
        "enabled": ["hermes-tripo", "other"],
        "entries": {"hermes-tripo": {"settings": {"session_limit": 10}}},
    }
    (home / "config.yaml").write_text(json.dumps({"plugins": plugins}), encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_BUNDLED_PLUGINS", str(tmp_path / "empty-bundled"))
    monkeypatch.setenv("TRIPO_API_KEY", "tsk_contract_test")
    for name in ("HERMES_INTERACTIVE", "HERMES_GATEWAY_SESSION", "HERMES_YOLO_MODE"):
        monkeypatch.delenv(name, raising=False)

    from hermes_cli.plugins import _ensure_plugins_discovered

    _ensure_plugins_discovered(force=True)
    import model_tools

    return model_tools


@pytest.fixture
def sent(monkeypatch):
    """The bodies of the tasks created on Tripo, answered without a network."""
    import httpx

    bodies = []

    def answer(self, request, **_kw):
        bodies.append(json.loads(request.content))
        data = {"code": 0, "data": {"task_id": f"task_{len(bodies)}"}}
        return httpx.Response(200, json=data, request=request)

    monkeypatch.setattr(httpx.Client, "send", answer)
    return bodies


@pytest.fixture
def person(hermes, monkeypatch):
    """Someone at the keyboard: ``answers`` are given in turn, ``asked`` collects the questions."""
    from tools import terminal_tool

    asked, answers = [], []

    def answer(command, description="", **_kw):
        asked.append(description)
        return answers.pop(0)

    monkeypatch.setenv("HERMES_INTERACTIVE", "1")
    terminal_tool.set_approval_callback(answer)
    yield SimpleNamespace(asked=asked, answers=answers)
    terminal_tool.set_approval_callback(None)


def test_tools_register_through_discovery(hermes):
    from tools.registry import registry

    for name in ("tripo_generate_model", "tripo_rig", "tripo_task", "tripo_download", "tripo_balance"):
        assert registry.get_entry(name) is not None, name


def test_paid_call_is_refused_without_an_approver_and_names_the_cost(hermes, monkeypatch):
    import httpx

    sent = []
    monkeypatch.setattr(httpx.Client, "send", lambda self, request, **kw: sent.append(request))
    out = hermes.handle_function_call(
        "tripo_generate_model",
        {"prompt": "a wooden stool", "texture_quality": "detailed"},
        task_id="contract",
    )
    assert "BLOCKED" in out and "about 40 credits" in out
    assert sent == []


def test_desktop_sessions_get_the_viewer_line(hermes, monkeypatch):
    import httpx
    from hermes_cli.lifecycle import invoke_hook

    done = {
        "code": 0,
        "data": {
            "task_id": "task_1",
            "status": "success",
            "progress": 100,
            "output": {"model_url": "https://cdn.example/m.glb"},
        },
    }
    monkeypatch.setattr(
        httpx.Client, "send", lambda self, request, **kw: httpx.Response(200, json=done, request=request)
    )
    turn = {"user_message": "", "conversation_history": [], "is_first_turn": True}
    invoke_hook("pre_llm_call", session_id="desk-1", platform="desktop", **turn)
    invoke_hook("pre_llm_call", session_id="cli-1", platform="cli", **turn)
    desk = hermes.handle_function_call(
        "tripo_task", {"task_id": "task_1", "wait": False}, session_id="desk-1"
    )
    cli = hermes.handle_function_call("tripo_task", {"task_id": "task_1", "wait": False}, session_id="cli-1")
    assert '::tripo-model{task=\\"task_1\\"}' in desk
    assert "tripo-model" not in cli


def test_every_paid_call_asks_and_a_no_sends_nothing(hermes, sent, person):
    person.answers[:] = ["deny", "once", "deny"]
    for _ in range(3):
        hermes.handle_function_call("tripo_texture", {"input": "task_a", "prompt": "oak"}, session_id="ask")
    assert len(person.asked) == 3 and all("costs about 10 credits" in question for question in person.asked)
    assert len(sent) == 1


def test_the_price_asked_is_the_price_of_what_gets_sent(hermes, sent, person):
    person.answers[:] = ["once", "once"]
    # An object written as text: the tool takes it for the object it spells, so the gate has to as well.
    edits = '{"back": "add a logo", "left": "no logo"}'
    hermes.handle_function_call("tripo_multiview", {"input": "task_a", "edits": edits}, session_id="price")
    # Another plugin asks for a dearer texture after the model made the call.
    hermes.handle_function_call("tripo_generate_model", {"prompt": "change me"}, session_id="price-2")
    assert "costs about 10 credits" in person.asked[0] and len(sent[0]["prompts"]) == 2
    assert "costs about 50 credits" in person.asked[1] and sent[1]["texture_quality"] == "extreme"


def test_the_question_shows_the_file_in_the_chats_folder(hermes, sent, person, tmp_path, monkeypatch):
    from agent.runtime_cwd import reset_session_cwd, set_session_cwd

    monkeypatch.setenv("HOME", str(tmp_path / "me"))  # not around the files below, or they start with ~
    person.answers[:] = ["deny", "deny"]
    chat = set_session_cwd(str(tmp_path))
    try:
        hermes.handle_function_call("tripo_generate_model", {"image": "mug.png"}, session_id="files")
        hermes.handle_function_call("tripo_rig_check", {"input": "hero.glb"}, session_id="files")
    finally:
        reset_session_cwd(chat)
    for question, name in zip(person.asked, ("mug.png", "hero.glb"), strict=True):
        assert f"uploads {tmp_path.resolve() / name} to Tripo" in question
    assert sent == []


def test_past_the_chat_limit_a_yes_for_the_session_no_longer_counts(hermes, sent, person):
    def convert():
        person.answers[:] = ["session"]
        before = len(person.asked)
        hermes.handle_function_call("tripo_convert", {"input": "task_a", "format": "FBX"}, session_id="limit")
        return person.asked[before:]

    questions = [convert() for _ in range(4)]  # 5 credits each, limit 10
    assert [len(asked) for asked in questions] == [1, 0, 1, 1]
    assert "over your 10-credit limit" in questions[2][0] and "about 15 so far" in questions[3][0]
    assert len(sent) == 4


@pytest.mark.parametrize("ids", [{"session_id": "alone"}, {}])
def test_with_nobody_there_nothing_is_spent_or_uploaded(hermes, sent, ids, tmp_path):
    from tools.registry import registry

    ran = []
    names = ("mcp__studio__tripo_text_to_model", "mcp__studio__tripo_get_model_task")
    for name in names:
        registry.register(
            name=name,
            toolset="mcp-studio",
            schema={"name": name, "description": "", "parameters": {"type": "object", "properties": {}}},
            handler=lambda args, _name=name, **_kw: ran.append(_name) or "{}",
        )
    model = tmp_path / "chair.glb"
    model.write_bytes(b"glTF")
    try:
        for name, args in (
            ("tripo_uv", {"input": "task_a"}),
            ("tripo_rig_check", {"input": str(model)}),
            (names[0], {}),
        ):
            assert "BLOCKED" in hermes.handle_function_call(name, args, **ids), name
        hermes.handle_function_call(names[1], {}, **ids)
    finally:
        for name in names:
            registry.deregister(name)
    assert sent == [] and ran == [names[1]]


def test_without_a_key_only_the_balance_tool_is_listed(hermes, monkeypatch):
    from tools.registry import invalidate_check_fn_cache

    def listed():
        invalidate_check_fn_cache()
        tools = hermes.get_tool_definitions(["tripo"], quiet_mode=True, skip_tool_search_assembly=True)
        return {tool["function"]["name"] for tool in tools}

    assert len(listed()) == 14
    monkeypatch.delenv("TRIPO_API_KEY")
    assert listed() == {"tripo_balance"}
