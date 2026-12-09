# -*- coding: utf-8 -*-
"""MCP stdio-сервер. Инструменты видят все базы из реестра (~/.1c-kb/projects.json)."""
from pathlib import Path

from .config import dump_dir, index_dir, load_registry
from .engine import card_by_name, fmt, search

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer

INSTRUCTIONS = """База знаний по выгрузке конфигурации 1С (метаданные + экспортные методы
общих модулей), гибрид vector+BM25, запросы лучше формулировать по-русски.

Как пользоваться:
1. Начни с kb_bases — узнаешь имена доступных баз и размер индексов; при
   нескольких базах параметр base обязателен во всех инструментах.
2. kb_search — для вопросов («где рассчитывается себестоимость»), поиска API и
   имён объектов; include_objects=false оставляет только код, exported=true —
   только экспортные методы (публичный API модулей).
3. kb_object — точное имя объекта (Справочник.Номенклатура → name=Номенклатура,
   mdtype=Catalogs): реквизиты, ТЧ, синонимы, пути к XML.
4. Проверь kb_status перед доверием индексу: индекс построен по выгрузке
   src/cf и может отставать от рабочих правок (устаревшие файлы — попроси
   человека запустить `1c-kb sync`).
5. Тела методов в выдаче обрезаны. module_path — путь внутри выгрузки;
   перед правкой кода открой файл целиком (по возможности через MCP
   1c-platform-tools), а не доверяй фрагменту из поиска."""

mcp = MCPServer("1c-kb", instructions=INSTRUCTIONS)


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


@mcp.tool()
def kb_bases() -> str:
    """Список доступных баз знаний (реестр ~/.1c-kb/projects.json) с числом
    записей в индексах. Имя из списка — значение параметра base."""
    reg = load_registry()
    if not reg:
        return "реестр пуст: запусти `1c-kb init` в проекте с выгрузкой src/cf"
    import lancedb
    out = []
    for name, info in reg.items():
        from .config import load_config
        idir = index_dir(Path(info["path"]), load_config(Path(info["path"])))
        tables = ""
        try:
            db = lancedb.connect(str(idir))
            tables = ", ".join(f"{t}={db.open_table(t).count_rows()}"
                               for t in db.table_names())
        except Exception:
            tables = "индекс не построен"
        out.append(f"{name}: {info['path']}  [{tables}]")
    return "\n".join(out)


@mcp.tool()
def kb_status(base: str = "") -> str:
    """Свежесть индекса базы: пути, число записей, устаревшие/удалённые файлы
    относительно выгрузки. Если устарело > 0 — индекс отстаёт, попроси
    запустить `1c-kb sync`; результаты поиска по устаревшим файлам неполны."""
    try:
        idir, _ = _index_for(base)
    except ValueError as e:
        return str(e)
    reg = load_registry()
    if not base and len(reg) == 1:
        base = next(iter(reg))
    from .config import load_config
    root = Path(reg[base]["path"])
    cfg = load_config(root)
    cf = dump_dir(root, cfg)
    import lancedb
    db = lancedb.connect(str(idir))
    lines = [f"проект: {root}", f"выгрузка: {cf}", f"индекс: {idir}",
             f"области: {', '.join(cfg.get('scopes', []))}"]
    for t in db.table_names():
        lines.append(f"  {t}: {db.open_table(t).count_rows()} записей")
    from .sync import stale_count
    stale, missing = stale_count(cf, idir)
    lines.append(f"устарело: {stale} изменено, {missing} удалено"
                 + (" — нужен 1c-kb sync" if stale or missing else ""))
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run(transport="stdio")
