# -*- coding: utf-8 -*-
"""selfupdate: проверка новых версий пакета.

Источник истины по «последней версии» (по порядку):
  1. PyPI (когда пакет будет опубликован);
  2. последний GitHub release;
  3. максимальный тег репозитория;
  4. version в pyproject.toml ветки main (raw.githubusercontent).
Все сетевые сбои молча игнорируются: полностью офлайн — никаких сообщений.
Кэш последней проверки: ~/.1c-kb/update.json (last_check пишется и при неудаче,
чтобы офлайн не долбил сеть при каждом запуске).
"""
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

REPO = "olegkatilevsky-create/1c-kb"
GIT_URL = f"git+https://github.com/{REPO}.git"
PYPI_NAME = "1c-kb"
DIST = "1c-kb"                       # имя установленной дистрибуции
CACHE = Path.home() / ".1c-kb" / "update.json"
DEFAULT_DAYS = 7
_TIMEOUT = 2.5

_HEADERS = {"User-Agent": "1c-kb"}


def installed_version() -> str:
    """Версия установленного пакета; при отсутствии метаданных — из __init__."""
    try:
        from importlib.metadata import version
        return version(DIST)
    except Exception:
        from . import __version__
        return __version__


def _ver(s: str) -> tuple:
    nums = re.findall(r"\d+", str(s).lstrip("vV"))
    return tuple(int(x) for x in nums[:4]) or (0,)


def _get(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _get_json(url: str, timeout: float):
    return json.loads(_get(url, timeout).decode("utf-8"))


def latest_version(timeout: float = _TIMEOUT):
    """Последняя доступная версия (PyPI → release → тег → main/pyproject) или None."""
    try:  # PyPI: когда пакет там появится
        info = _get_json(f"https://pypi.org/pypi/{PYPI_NAME}/json", timeout)
        v = info.get("info", {}).get("version")
        if v:
            return v
    except Exception:
        pass
    try:  # последний release на GitHub
        tag = _get_json(f"https://api.github.com/repos/{REPO}/releases/latest",
                        timeout).get("tag_name")
        if tag:
            return tag
    except Exception:
        pass
    try:  # максимальный тег (тегов может и не быть)
        tags = [t["name"] for t in
                _get_json(f"https://api.github.com/repos/{REPO}/tags", timeout)
                if re.match(r"v?\d", t["name"])]
        if tags:
            return max(tags, key=_ver)
    except Exception:
        pass
    try:  # версия в pyproject.toml ветки main
        raw = _get(f"https://raw.githubusercontent.com/{REPO}/main/pyproject.toml",
                   timeout).decode("utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', raw, re.M)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


def _load_cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(latest, checked: float):
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({"last_check": checked, "latest": latest}),
                         encoding="utf-8")
    except Exception:
        pass


def _disabled() -> bool:
    return bool(os.environ.get("1C_KB_NO_UPDATE_CHECK"))


def _interval_days() -> int:
    try:
        return max(0, int(os.environ.get("1C_KB_UPDATE_CHECK_DAYS", DEFAULT_DAYS)))
    except ValueError:
        return DEFAULT_DAYS


def check_now(timeout: float = _TIMEOUT):
    """Принудительная проверка; обновляет кэш. -> (installed, latest|None)."""
    latest = latest_version(timeout)
    _save_cache(latest, time.time())
    return installed_version(), latest


def maybe_notify(interval_days=None):
    """Ненавязчивое «available: …» в stderr не чаще раза в N дней; офлайн — молчит."""
    if _disabled():
        return
    try:
        days = interval_days if interval_days is not None else _interval_days()
        cache = _load_cache()
        fresh = (time.time() - cache.get("last_check", 0)) < days * 86400
        if fresh:
            return  # сообщение уже показали на прошлой проверке
        installed, latest = check_now(timeout=2.0)
        if latest and _ver(latest) > _ver(installed):
            print(f"available: 1c-kb {latest} — pip install --upgrade {GIT_URL}",
                  file=sys.stderr)
    except Exception:
        pass  # уведомление не должно ломать команду


def is_editable_install() -> bool:
    try:
        from importlib.metadata import distribution
        raw = distribution(DIST).read_text("direct_url.json")
        data = json.loads(raw) if raw else {}
        return bool(data.get("editable") or data.get("dir_info", {}).get("editable"))
    except Exception:
        return False
