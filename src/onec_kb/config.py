# -*- coding: utf-8 -*-
"""Поиск и конфигурация проекта: детект выгрузки, конфиг, реестр баз."""
import json
import os
from pathlib import Path

HOME = Path.home()
REGISTRY = HOME / ".1c-kb" / "projects.json"
CONFIG_NAME = ".1c-kb.json"

DEFAULT_SCOPES = ["cards", "modules-exported", "calls"]
ALL_SCOPES = DEFAULT_SCOPES + ["modules-all", "modules-object-form"]


def find_project(start=None):
    """Корень проекта 1С. Сначала раскладка 1C Platform Tools (вверх до
    packagedef/src/cf), затем fallback: уже инициализированный проект
    (.1c-kb.json) или плоская выгрузка конфигуратора (папка с
    Configuration.xml/ConfigDumpInfo.xml прямо в себе, без src/cf).
    При конфликте src/cf/packagedef имеют приоритет."""
    cur = Path(start or os.getcwd()).resolve()
    dirs = [cur] + list(cur.parents)
    for d in dirs:
        if (d / "src" / "cf").is_dir() or (d / "packagedef").exists():
            return d
    for d in dirs:
        if (d / CONFIG_NAME).exists() or looks_like_dump(d):
            return d
    return None


def looks_like_dump(p: Path) -> bool:
    return (p / "ConfigDumpInfo.xml").exists() or (p / "Configuration.xml").exists()


def load_config(root: Path) -> dict:
    f = root / CONFIG_NAME
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return {}


def save_config(root: Path, cfg: dict):
    (root / CONFIG_NAME).write_text(json.dumps(cfg, ensure_ascii=False, indent=1),
                                    encoding="utf-8")


def index_dir(root: Path, cfg: dict) -> Path:
    d = Path(cfg.get("index", ".1c-kb"))
    return d if d.is_absolute() else root / d


def dump_dir(root: Path, cfg: dict) -> Path:
    d = Path(cfg.get("dump", "src/cf"))
    return d if d.is_absolute() else root / d


def resolve_base(base=None):
    """-> (root, cfg). base: имя из реестра, путь к проекту или None (cwd)."""
    reg = load_registry()
    if base and base in reg:
        root = Path(reg[base]["path"])
        return root, load_config(root)
    if base and Path(base).exists():
        root = Path(base).resolve()
        return root, load_config(root)
    root = find_project()
    if root is None:
        raise SystemExit("не проект 1С (нет src/cf/packagedef/.1c-kb.json/выгрузки) "
                         "и база не указана (--base)")
    return root, load_config(root)


def load_registry() -> dict:
    if REGISTRY.exists():
        return json.loads(REGISTRY.read_text(encoding="utf-8"))
    return {}


def registry_put(name: str, root: Path):
    reg = load_registry()
    reg[name] = {"path": str(root)}
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY.write_text(json.dumps(reg, ensure_ascii=False, indent=1),
                        encoding="utf-8")
