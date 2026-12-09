# -*- coding: utf-8 -*-
"""CLI: 1c-kb init|sync|search|status|serve|list|card"""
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
        sys.exit("не нашёл проект: укажи путь к корню (или к src/cf) явно: 1c-kb init PATH")
    if root.name == "cf" and (root / "Configuration.xml").exists():
        cf, root = root, root.parent.parent
    else:
        cf = dump_dir(root, {"dump": args.dump} if args.dump else {})
    if not looks_like_dump(cf):
        sys.exit(f"в {cf} нет выгрузки конфигурации (нет ConfigDumpInfo.xml/Configuration.xml).\n"
                 f"Выгрузи через 1C Platform Tools (dump config) и повтори.")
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
    print("готово")


def cmd_sync(args):
    root, cfg, cf, idir = _roots(args)
    from .sync import sync_modules
    scopes = args.scope or cfg.get("scopes", DEFAULT_SCOPES)
    if "cards" in scopes and (args.cards or "objects" not in _tables(idir)):
        from .sync import build_cards
        build_cards(cf, idir, rebuild=args.cards)
    for sc in scopes:
        if sc.startswith("modules-"):
            sync_modules(cf, idir, sc)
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
    cards, methods = search(idir, args.query, args.top, args.exported,
                            not args.no_objects)
    if cards:
        print("═ Метаданные:")
        print("\n".join(fmt(r) for r in cards))
    if methods:
        print("═ Код:")
        print("\n".join(fmt(r) for r in methods))
    if not cards and not methods:
        print("ничего не найдено (индекс пуст? 1c-kb sync)")


def cmd_card(args):
    from .engine import card_by_name
    _, _, _, idir = _roots(args)
    rows = card_by_name(idir, args.name, args.mdtype)
    if not rows:
        sys.exit(f"объект «{args.name}» не найден")
    for r in rows:
        print(f"{r['signature']}  |  {r['module_path']}\n{r['doc']}\n{r['body']}\n")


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
    stale, missing = stale_count(cf, idir)
    print(f"области: {', '.join(cfg.get('scopes', []))}")
    print(f"устарело: {stale} файлов изменено, {missing} удалено"
          + (" — запусти 1c-kb sync" if stale or missing else ""))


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


def main(argv=None):
    ap = argparse.ArgumentParser(prog="1c-kb",
                                 description="Векторная база знаний по выгрузке конфигурации 1С")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="найти выгрузку, построить индекс")
    p.add_argument("path", nargs="?", help="корень проекта или src/cf")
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

    p = sub.add_parser("search", help="гибридный поиск")
    p.add_argument("query")
    p.add_argument("--top", type=int, default=8)
    p.add_argument("--exported", action="store_true")
    p.add_argument("--no-objects", action="store_true")
    p.add_argument("--base")

    p = sub.add_parser("card", help="карточка объекта по точному имени")
    p.add_argument("name")
    p.add_argument("--mdtype", default="")
    p.add_argument("--base")

    p = sub.add_parser("status", help="покрытие и устаревание")
    p.add_argument("--base")
    sub.add_parser("list", help="реестр баз")

    sub.add_parser("serve", help="MCP-сервер (stdio)")

    p = sub.add_parser("web", help="веб-интерфейс поиска (для аналитиков без консоли)")
    p.add_argument("--host", default="127.0.0.1", help="0.0.0.0 — доступ из локальной сети")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--base", default=None, help="база по умолчанию (если в реестре несколько)")

    args = ap.parse_args(argv)
    {"init": cmd_init, "sync": cmd_sync, "search": cmd_search,
     "card": cmd_card, "status": cmd_status, "list": cmd_list,
     "serve": cmd_serve, "web": cmd_web}[args.cmd](args)


if __name__ == "__main__":
    main()
