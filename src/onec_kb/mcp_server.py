# -*- coding: utf-8 -*-
"""MCP stdio-сервер. Инструменты видят все базы из реестра (~/.1c-kb/projects.json)."""
from pathlib import Path

from .config import dump_dir, index_dir, load_registry
from .engine import card_by_name, fmt, search

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer

mcp = MCPServer("1c-kb")


def _index_for(base):
    reg = load_registry()
    if base and base in reg:
        root = Path(reg[base]["path"])
        from .config import load_config
        return index_dir(root, load_config(root)), list(reg)
    if len(reg) == 1:
        root = Path(next(iter(reg.values()))["path"])
        from .config import load_config
        return index_dir(root, load_config(root)), list(reg)
    if not reg:
        raise ValueError("реестр пуст: запусти 1c-kb init в проекте базы")
    raise ValueError(f"укажи base из {sorted(reg)}")


@mcp.tool()
def kb_search(query: str, base: str = "", top: int = 6, exported: bool = False,
              include_objects: bool = True) -> str:
    """Гибридный (вектор+BM25) поиск по базе знаний конфигурации 1С.

    query — вопрос или имя объекта/функции (рус.). base — имя базы из
    `1c-kb list` (обязательно, если баз больше одной). Секции: Метаданные
    (карточки), Код (экспортные общие методы). Перед правкой кода открой
    файл из module_path — тело в выдаче обрезано."""
    try:
        idir, _ = _index_for(base)
    except ValueError as e:
        return str(e)
    cards, methods = search(idir, query, top, exported, include_objects)
    out = []
    if cards:
        out.append("═ Метаданные:")
        out += [fmt(r) for r in cards]
    if methods:
        out.append("═ Код:")
        out += [fmt(r) for r in methods]
    return "\n".join(out) if out else "ничего не найдено"


@mcp.tool()
def kb_object(name: str, mdtype: str = "", base: str = "") -> str:
    """Карточка метаданных 1С по точному имени: реквизиты, табличные части,
    синонимы. mdtype: Catalogs, Documents, InformationRegisters,
    AccumulationRegisters, CommonModules, Reports, DataProcessors, Enums..."""
    try:
        idir, _ = _index_for(base)
    except ValueError as e:
        return str(e)
    rows = card_by_name(idir, name, mdtype)
    if not rows:
        return f"объект «{name}» не найден (уточни mdtype)"
    return "\n\n".join(
        f"{r['signature']}  |  {r['module_path']}\n{r['doc']}\n{r['body']}"
        for r in rows)


if __name__ == "__main__":
    mcp.run(transport="stdio")
