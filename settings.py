"""The plugin's settings: Settings → Plugins in Hermes (``config_schema`` in plugin.yaml), stored as
``plugins.entries.hermes-tripo.settings.<key>``. Unset keys fall back to an env var where one
existed before settings did, then to the default.

``services`` is what Hermes gives this plugin in one profile: these settings, the API key and the
profile's folder."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from hermes_sdk import Services

logger = logging.getLogger(__name__)

_services: Callable[[], Services] | None = None


def bind(services: Callable[[], Services]) -> None:
    """Say how to reach the profile's ``Services``. Hermes loads a copy of this package for each profile
    (``__init__.py``); the Desktop backend is one copy for all of them, so there it is asked again on
    every use and answers for the profile of the request (``dashboard/plugin_api.py``)."""
    global _services
    _services = services


def services() -> Services:
    if _services is None:
        raise RuntimeError("bind() has not been called")
    return _services()


def _stored(key: str) -> Any:
    try:
        return services().settings.get(key, None)
    except Exception:
        logger.debug("tripo: could not read the setting %s", key, exc_info=True)
        return None


def get(key: str, default: Any, *, env: str = "") -> Any:
    value = _stored(key)
    if value is None and env:
        value = os.environ.get(env) or None
    return default if value is None else value


def as_int(value: Any, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default
