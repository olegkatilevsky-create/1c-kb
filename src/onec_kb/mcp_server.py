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
   (src/cf или плоская выгрузка конфигуратора) и может отставать от рабочих
   правок (устаревшие файлы — попроси
   человека запустить `1c-kb sync`).
5. Тела методов в выдаче обрезаны. module_path — путь внутри выгрузки;
   перед правкой кода открой файл целиком (по возможности через MCP
   1c-platform-tools), а не доверяй фрагменту из поиска.
6. Для вопросов о связях кода — kb_callers(кто вызывает функцию),
   kb_overrides(где переопределён хук) и kb_impact(зона поражения: что сломается
   при изменении, транзитивно на глубину N): определения, места вызова, &Вместо,
   динамические вызовы. Статика: вызовы через рефлексность-итерации по
   «Переопределяемым» модулям видны как определения, но не как конкретные
   вызовы.
7. Тематические границы кода задаёт подсистема: kb_subsystems (список /
   содержимое / где объект) и kb_search(subsystem=...) — искать только в
   подсистеме; карточка kb_object показывает подсистемы объекта.
8. kb_deadapi — экспортные методы общих модулей без вызовов в графе (кандидаты
   на удаление). Это эвристика: внешние обработки, расширения и динамический
   dispatch не видны — не удаляй по одному этому списку."""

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
              include_objects: bool = True, subsystem: str = "") -> str:
    """Гибридный (вектор+BM25) поиск по базе знаний конфигурации 1С.

    query — вопрос или имя объекта/функции (рус.). base — имя базы из
    `1c-kb list` (обязательно, если баз больше одной). subsystem — фильтр по
    подсистеме (имя или русский синоним, список в kb_subsystems) — ищет
    только среди объектов подсистемы. Секции: Метаданные (карточки), Код
    (экспортные общие методы). Перед правкой кода открой файл из module_path —
    тело в выдаче обрезано."""
    try:
        idir, _ = _index_for(base)
    except ValueError as e:
        return str(e)
    try:
        cards, methods = search(idir, query, top, exported, include_objects,
                                subsystem or None)
    except ValueError as e:
        return str(e)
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
    out = []
    try:
        from .subs import subsystems_of
        subs = subsystems_of(idir, name)
        if subs:
            out.append("Подсистемы: " + ", ".join(subs))
    except ValueError:
        pass
    out.append("\n\n".join(
        f"{r['signature']}  |  {r['module_path']}\n{r['doc']}\n{r['body']}"
        for r in rows))
    return "\n".join(out)


@mcp.tool()
def kb_subsystems(name: str = "", obj: str = "", base: str = "") -> str:
    """Подсистемы конфигурации (иерархия уже развёрнута). Без параметров —
    список с числом объектов; name — содержимое подсистемы (имя или русский
    синоним); obj — в какие подсистемы входит объект (например Номенклатура).
    Значение name удобно передавать в kb_search(subsystem=...)."""
    try:
        idir, _ = _index_for(base)
        from .subs import list_subs, resolve, sub_objects, subsystems_of
        if obj:
            subs = subsystems_of(idir, obj)
            return (f"{obj}: " + ", ".join(subs)) if subs else \
                f"объект «{obj}» не входит ни в одну подсистему"
        if name:
            real = resolve(idir, name)
            if real is None:
                return f"подсистема не найдена: {name} (список без name)"
            rows = sub_objects(idir, real)
            return f"{real} ({len(rows)} объектов):\n" + "\n".join(
                f"  {md}.{o}" for md, o in rows[:300])
        return "\n".join(f"{n} [{c}] {s}" for n, s, c in list_subs(idir))
    except ValueError as e:
        return str(e)


@mcp.tool()
def kb_bases() -> str:
    """Список доступных баз знаний (реестр ~/.1c-kb/projects.json) с числом
    записей в индексах. Имя из списка — значение параметра base."""
    reg = load_registry()
    if not reg:
        return ("реестр пуст: запусти `1c-kb init` в проекте с выгрузкой "
                "(src/cf от 1C Platform Tools или плоская выгрузка конфигуратора)")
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


@mcp.tool()
def kb_callers(name: str, base: str = "", limit: int = 30) -> str:
    """Кто вызывает функцию/процедуру 1С по имени: определения во всех модулях
    + места вызова (квалифицированные ОбщиеМодуль.Ф(), динамические
    ПолучитьОбщийМодуль/Вычислить, локальные, подмены &Вместо). Требует область
    calls (1c-kb sync --scope calls)."""
    try:
        idir, _ = _index_for(base)
        from .calls import fmt_callers, q_callers
        defs, rows = q_callers(idir, name, limit)
    except ValueError as e:
        return str(e)
    return fmt_callers(name, defs, rows)


@mcp.tool()
def kb_overrides(name: str, base: str = "") -> str:
    """Где функция определена и переопределена: все модули с таким именем
    функции (хуки «*Переопределяемый») + прямые подмены &Вместо. Показывает
    экспортированность и признак хука."""
    try:
        idir, _ = _index_for(base)
        from .calls import fmt_overrides, q_overrides
        defs, direct = q_overrides(idir, name)
    except ValueError as e:
        return str(e)
    return fmt_overrides(name, defs, direct)


@mcp.tool()
def kb_impact(name: str, base: str = "", depth: int = 3, limit: int = 60) -> str:
    """Blast radius: что сломается, если изменить функцию/процедуру. Обратное
    транзитивное замыкание графа вызовов на глубину depth: зависимые модуль-методы
    с расстоянием (1 = прямой вызывающий), группировка по метаданным-объектам.
    Отвечает на «кого предупредить / что тестировать после правки». Требует
    область calls. Для одного шага назад — kb_callers."""
    try:
        idir, _ = _index_for(base)
        from .calls import fmt_impact, q_impact
        defs, rows, trunc = q_impact(idir, name, depth)
    except ValueError as e:
        return str(e)
    return fmt_impact(name, defs, rows, depth, limit, trunc)


@mcp.tool()
def kb_deadapi(base: str = "", module: str = "", limit: int = 100,
               include_hooks: bool = False) -> str:
    """Мёртвый API: экспортные методы общих модулей, которые не вызывает никто
    в графе вызовов — кандидаты на удаление/скрытие. Хуки *Переопределяемый,
    модули обновления ИБ и обработчики ПРЦ исключены как точки входа платформы
    (include_hooks=true — вернуть и их). Не видны вызовы из внешних обработок,
    расширений и не-литерального Вычислить — перед удалением перепроверь."""
    try:
        idir, _ = _index_for(base)
        from .calls import fmt_deadapi, q_deadapi
        rows, total, dead = q_deadapi(idir, module, include_hooks, limit)
    except ValueError as e:
        return str(e)
    return fmt_deadapi(rows, total, dead, module, limit)


if __name__ == "__main__":
    mcp.run(transport="stdio")
