# -*- coding: utf-8 -*-
"""CLI: 1c-kb init|sync|search|status|serve|list|card|selfupdate"""
import argparse
import sys
from pathlib import Path

from .config import (ALL_SCOPES, DEFAULT_SCOPES, dump_dir, find_project,
                     index_dir, load_config, load_registry, looks_like_dump,
                     registry_put, resolve_base, save_config)


def _roots(args):
    root, cfg = resolve_base(getattr(args, "base", None))
    return root, cfg, dump_dir(root, cfg), index_dir(root, cfg)


def cmd_init(args):
    root = Path(args.path).resolve() if args.path else find_project()
    if root is None:
        sys.exit("не нашёл проект: укажи путь к корню (или к выгрузке) явно: 1c-kb init PATH")
    if root.name == "cf" and (root / "Configuration.xml").exists():
        cf, root = root, root.parent.parent
    else:
        cf = dump_dir(root, {"dump": args.dump} if args.dump else {})
        if not args.dump and not looks_like_dump(cf) and looks_like_dump(root):
            cf = root  # плоская выгрузка конфигуратора: корень проекта и есть выгрузка
    if not looks_like_dump(cf):
        sys.exit(f"в {cf} нет выгрузки конфигурации (нет ConfigDumpInfo.xml/Configuration.xml).\n"
                 f"Выгрузи через 1C Platform Tools (dump config → src/cf) или конфигуратором\n"
                 f"(«Выгрузить конфигурацию в XML…» прямо в папку проекта) и повтори.")
    cfg = load_config(root)
    cfg["dump"] = str(cf.relative_to(root)) if cf.is_relative_to(root) else str(cf)
    cfg["index"] = args.index
    cfg["scopes"] = args.scope or DEFAULT_SCOPES
    save_config(root, cfg)
    name = args.name or root.name
    registry_put(name, root)
    print(f"проект: {root}\nвыгрузка: {cf}\nиндекс: {index_dir(root, cfg)}\nбазы: {name}")
    idir = index_dir(root, cfg)
    if args.skip_build:
        print("(построение пропущено: --skip-build)")
        return
    from .sync import build_cards, sync_modules
    if "cards" in cfg["scopes"]:
        build_cards(cf, idir, rebuild=True)
    for sc in cfg["scopes"]:
        if sc.startswith("modules-"):
            sync_modules(cf, idir, sc)
        elif sc == "calls":
            from .calls import sync_calls
            sync_calls(cf, idir)
    print("готово")


def cmd_sync(args):
    root, cfg, cf, idir = _roots(args)
    from .sync import sync_modules
    scopes = args.scope or cfg.get("scopes", DEFAULT_SCOPES)
    if "cards" in scopes and (args.cards or "objects" not in _tables(idir)):
        from .sync import build_cards
        build_cards(cf, idir, rebuild=args.cards)
    if "cards" in scopes:
        from .subs import build_subsystems
        build_subsystems(cf, idir)
    for sc in scopes:
        if sc.startswith("modules-"):
            sync_modules(cf, idir, sc)
        elif sc == "calls":
            from .calls import sync_calls
            sync_calls(cf, idir, rebuild=args.graph)
    if args.scope:  # добавили новую область — запоминаем
        cfg["scopes"] = sorted(set(cfg.get("scopes", [])) | set(args.scope))
        save_config(root, cfg)


def _tables(idir):
    import lancedb
    try:
        return list(lancedb.connect(str(idir)).table_names())
    except Exception:
        return []


def cmd_search(args):
    from .engine import fmt, search
    _, _, _, idir = _roots(args)
    try:
        cards, methods = search(idir, args.query, args.top, args.exported,
                                not args.no_objects, args.subsystem)
    except ValueError as e:
        sys.exit(str(e))
    scope = f" (подсистема: {args.subsystem})" if args.subsystem else ""
    if cards:
        print(f"═ Метаданные{scope}:")
        print("\n".join(fmt(r) for r in cards))
    if methods:
        print(f"═ Код{scope}:")
        print("\n".join(fmt(r) for r in methods))
    if not cards and not methods:
        print("ничего не найдено (индекс пуст? 1c-kb sync)")
    from .update import maybe_notify
    maybe_notify()


def cmd_card(args):
    from .engine import card_by_name
    _, _, _, idir = _roots(args)
    rows = card_by_name(idir, args.name, args.mdtype)
    if not rows:
        sys.exit(f"объект «{args.name}» не найден")
    for r in rows:
        print(f"{r['signature']}  |  {r['module_path']}\n{r['doc']}\n{r['body']}\n")


def cmd_callers(args):
    from .calls import fmt_callers, q_callers
    _, _, _, idir = _roots(args)
    try:
        defs, rows = q_callers(idir, args.name, args.limit)
    except ValueError as e:
        sys.exit(str(e))
    print(fmt_callers(args.name, defs, rows))


def cmd_overrides(args):
    from .calls import fmt_overrides, q_overrides
    _, _, _, idir = _roots(args)
    try:
        defs, direct = q_overrides(idir, args.name)
    except ValueError as e:
        sys.exit(str(e))
    print(fmt_overrides(args.name, defs, direct))


def cmd_callees(args):
    from .calls import fmt_callees, q_callees
    _, _, _, idir = _roots(args)
    try:
        rows = q_callees(idir, args.module, args.limit)
    except ValueError as e:
        sys.exit(str(e))
    print(fmt_callees(args.module, rows))


def cmd_impact(args):
    from .calls import fmt_impact, q_impact
    _, _, _, idir = _roots(args)
    try:
        defs, rows, trunc = q_impact(idir, args.name, args.depth)
    except ValueError as e:
        sys.exit(str(e))
    print(fmt_impact(args.name, defs, rows, args.depth, args.limit, trunc))


def cmd_deadapi(args):
    from .calls import fmt_deadapi, q_deadapi
    _, _, _, idir = _roots(args)
    try:
        rows, total, dead = q_deadapi(idir, args.module, args.hooks, args.limit)
    except ValueError as e:
        sys.exit(str(e))
    print(fmt_deadapi(rows, total, dead, args.module, args.limit))


def cmd_subsystems(args):
    from .subs import list_subs, resolve, sub_objects, subsystems_of
    _, _, _, idir = _roots(args)
    try:
        if args.object:
            names = subsystems_of(idir, args.object)
            if not names:
                print(f"объект «{args.object}» не входит ни в одну подсистему")
            else:
                print("подсистемы: " + ", ".join(names))
            return
        if args.name:
            name = resolve(idir, args.name)
            if name is None:
                sys.exit(f"подсистема не найдена: {args.name} "
                         "(список: 1c-kb subsystems)")
            rows = sub_objects(idir, name)
            print(f"=== {name} ({len(rows)} объектов) ===")
            cur = None
            for md, obj in rows[: args.limit]:
                if md != cur:
                    print(f"[{md}]")
                    cur = md
                print(f"  {obj}")
            return
        rows = list_subs(idir)
        print(f"подсистем: {len(rows)}")
        for name, syn, cnt in rows[: args.limit]:
            print(f"{name:45.45} {cnt:5}  {syn[:40]}")
    except ValueError as e:
        sys.exit(str(e))


def cmd_status(args):
    root, cfg, cf, idir = _roots(args)
    from .sync import stale_count
    import lancedb
    print(f"проект: {root}\nвыгрузка: {cf}\nиндекс: {idir}")
    if not idir.exists():
        print("индекс не построен: 1c-kb init")
        return
    db = lancedb.connect(str(idir))
    for name in db.table_names():
        print(f"  таблица {name}: {db.open_table(name).count_rows()} записей")
    calls_db = idir / "calls.db"
    if calls_db.exists():
        import sqlite3
        con = sqlite3.connect(f"file:{calls_db}?mode=ro", uri=True)
        nd = con.execute("SELECT COUNT(*) FROM defs").fetchone()[0]
        ne = con.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        con.close()
        print(f"  граф вызовов: {nd} определений, {ne} вызовов")
    subs_db = idir / "subs.db"
    if subs_db.exists():
        import sqlite3
        con = sqlite3.connect(f"file:{subs_db}?mode=ro", uri=True)
        ns = con.execute("SELECT COUNT(*) FROM subs_names").fetchone()[0]
        nb = con.execute("SELECT COUNT(*) FROM subs").fetchone()[0]
        con.close()
        print(f"  подсистемы: {ns}, связей с объектами: {nb}")
    stale, missing = stale_count(cf, idir)
    print(f"области: {', '.join(cfg.get('scopes', []))}")
    print(f"устарело: {stale} файлов изменено, {missing} удалено"
          + (" — запусти 1c-kb sync" if stale or missing else ""))
    from .update import maybe_notify
    maybe_notify()


def cmd_list(args):
    reg = load_registry()
    if not reg:
        print("реестр пуст: 1c-kb init")
    for name, info in sorted(reg.items()):
        print(f"{name}: {info['path']}")


def cmd_serve(args):
    from .mcp_server import mcp
    mcp.run(transport="stdio")


def cmd_web(args):
    import uvicorn
    from .web import create_app
    print(f"1c-kb web → http://{args.host}:{args.port}")
    uvicorn.run(create_app(args.base), host=args.host, port=args.port, log_level="warning")


def cmd_selfupdate(args):
    import json as _json
    from .update import GIT_URL, check_now, is_editable_install, _ver
    installed, latest = check_now()
    behind = bool(latest) and _ver(latest) > _ver(installed)
    if args.json:
        print(_json.dumps({"installed": installed, "latest": latest,
                           "behind": behind}, ensure_ascii=False))
    elif latest is None:
        print(f"установлена: {installed}\nне удалось проверить обновление "
              f"(нет связи с PyPI/GitHub?) — офлайн молчим везде")
    elif behind:
        print(f"установлена:  {installed}\nдоступна:     {latest}")
        if is_editable_install():
            print(f"установка из исходников (editable) — обнови рабочую копию:\n"
                  f"  git -C <клон> pull && pip install -e <клон>")
        else:
            print(f"обновление: pip install --upgrade --force-reinstall --no-cache-dir {GIT_URL}"
                  f"   (или uv tool upgrade 1c-kb)")
    else:
        print(f"установлена актуальная версия: {installed}")
    if latest is None:
        sys.exit(1)
    if args.upgrade and behind and not is_editable_install():
        import subprocess
        rc = subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade",
                              "--force-reinstall", "--no-cache-dir", GIT_URL])
        sys.exit(rc)


def main(argv=None):
    from .update import installed_version
    ap = argparse.ArgumentParser(prog="1c-kb",
                                 description="Векторная база знаний по выгрузке конфигурации 1С")
    ap.add_argument("--version", action="version",
                    version=f"1c-kb {installed_version()}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="найти выгрузку, построить индекс")
    p.add_argument("path", nargs="?", help="корень проекта или выгрузка (src/cf либо плоская)")
    p.add_argument("--dump", help="путь к выгрузке относительно корня (по умолч. src/cf)")
    p.add_argument("--index", default=".1c-kb", help="директория индекса")
    p.add_argument("--name", help="имя базы в реестре (по умолч. имя папки)")
    p.add_argument("--scope", action="append", choices=ALL_SCOPES)
    p.add_argument("--skip-build", action="store_true",
                   help="только конфиг/реестр (например, индекс уже построен)")

    p = sub.add_parser("sync", help="инкрементальное обновление")
    p.add_argument("--base")
    p.add_argument("--scope", action="append", choices=ALL_SCOPES,
                   help="добавить область к индексируемым")
    p.add_argument("--cards", action="store_true", help="перестроить карточки")
    p.add_argument("--graph", action="store_true",
                   help="полный пересбор графа вызовов (после правки парсера)")

    p = sub.add_parser("search", help="гибридный поиск")
    p.add_argument("query")
    p.add_argument("--top", type=int, default=8)
    p.add_argument("--exported", action="store_true")
    p.add_argument("--no-objects", action="store_true")
    p.add_argument("--subsystem", help="фильтр по подсистеме (имя или синоним)")
    p.add_argument("--base")

    p = sub.add_parser("subsystems",
                       help="подсистемы: список / содержимое / где объект")
    p.add_argument("name", nargs="?", help="имя или синоним → её объекты")
    p.add_argument("--object", help="показать подсистемы этого объекта")
    p.add_argument("--limit", type=int, default=1000)
    p.add_argument("--base")

    p = sub.add_parser("card", help="карточка объекта по точному имени")
    p.add_argument("name")
    p.add_argument("--mdtype", default="")
    p.add_argument("--base")

    p = sub.add_parser("status", help="покрытие и устаревание")
    p.add_argument("--base")

    p = sub.add_parser("callers", help="кто вызывает функцию/процедуру")
    p.add_argument("name")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--base")
    p = sub.add_parser("overrides", help="где функция определена/переопределена")
    p.add_argument("name")
    p.add_argument("--base")
    p = sub.add_parser("callees", help="куда вызывает модуль (общий модуль или ключ)")
    p.add_argument("module")
    p.add_argument("--limit", type=int, default=60)
    p.add_argument("--base")

    p = sub.add_parser("impact",
                       help="blast radius: что сломается, если изменить метод")
    p.add_argument("name")
    p.add_argument("--depth", type=int, default=3,
                   help="глубина транзитивного замыкания (по умолч. 3)")
    p.add_argument("--limit", type=int, default=80, help="сколько зависимых показать")
    p.add_argument("--base")

    p = sub.add_parser("deadapi",
                       help="мёртвый API: экспортные методы общих модулей без вызовов")
    p.add_argument("--module", default="", help="фильтр по подстроке имени модуля")
    p.add_argument("--hooks", action="store_true",
                   help="включая хуки *Переопределяемый (по умолч. исключены)")
    p.add_argument("--limit", type=int, default=200)
    p.add_argument("--base")

    sub.add_parser("list", help="реестр баз")

    sub.add_parser("serve", help="MCP-сервер (stdio)")

    p = sub.add_parser("web", help="веб-интерфейс поиска (для аналитиков без консоли)")
    p.add_argument("--host", default="127.0.0.1", help="0.0.0.0 — доступ из локальной сети")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--base", default=None, help="база по умолчанию (если в реестре несколько)")

    p = sub.add_parser("selfupdate", help="проверить/установить обновление пакета")
    p.add_argument("--check", action="store_true",
                   help="только проверка (поведение по умолчанию)")
    p.add_argument("--upgrade", action="store_true",
                   help="обновить через pip (не для editable-установки)")
    p.add_argument("--json", action="store_true", help="машинный вывод")

    args = ap.parse_args(argv)
    {"init": cmd_init, "sync": cmd_sync, "search": cmd_search,
     "card": cmd_card, "status": cmd_status, "list": cmd_list,
     "callers": cmd_callers, "overrides": cmd_overrides, "callees": cmd_callees,
     "impact": cmd_impact, "deadapi": cmd_deadapi,
     "subsystems": cmd_subsystems, "selfupdate": cmd_selfupdate,
     "serve": cmd_serve, "web": cmd_web}[args.cmd](args)


if __name__ == "__main__":
    main()
