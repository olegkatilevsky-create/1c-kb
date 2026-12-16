# -*- coding: utf-8 -*-
"""Граф вызовов из всех .bsl: кто вызывает / где переопределено.

Хранение: sqlite <index>/calls.db (defs, edges), инкрементально по sha256
в общем state.json (ключи "calls::<путь>").

Рёбра: qualified (Модуль.Функция), local (вызов внутри модуля),
dynamic (ПолучитьОбщийМодуль("X").F / Вычислить("X.F")),
override (&Вместо("F") над функцией).
Ограничение v1: методы объектов (СправочникСсылка.М()) не разрешаются —
нет единого словаря методов; qualified фиксируется только для общих модулей.
"""
import re
import sqlite3
import time
from pathlib import Path

from .extract import RE_END, RE_METHOD, RE_START, read_bsl
from .sync import _sha, load_state, save_state

SCOPE = "calls"

RE_COMMENT = re.compile(r"//.*$")
RE_STRING = re.compile(r'"[^"\n]*"')
RE_QUAL = re.compile(
    r"(?<![\w.])([А-Яа-яЁёA-Za-z_][\w]*)\.([А-Яа-яЁёA-Za-z_][\w]*)\s*\(")
RE_LOCAL = re.compile(r"(?<![\w.])([А-Яа-яЁёA-Za-z_][\w]*)\s*\(")
RE_VMESTO = re.compile(r"&Вместо\(\s*\"([^\"]+)\"", re.IGNORECASE)
RE_DEF = re.compile(r"^\s*(?:Экспорт\s+)?(Функция|Процедура)\s+"
                    r"(?P<name>[А-Яа-яЁёA-Za-z_][А-Яа-яЁёA-Za-z0-9_]*)",
                    re.IGNORECASE)
RE_GETMOD = re.compile(
    r"ПолучитьОбщийМодуль\(\s*\"([^\"]+)\"\s*\)\s*\.\s*([А-Яа-яЁёA-Za-z_][\w]*)\s*\(",
    re.IGNORECASE)
RE_EVAL = re.compile(r"(?:Вычислить|ВычислитьВыражение)\(\s*\"([^\"]+)\"",
                     re.IGNORECASE)
RE_BSL_NAME = re.compile(r"\.bsl$", re.IGNORECASE)

MDTYPE_RU = {"Catalogs": "Справочник", "Documents": "Документ",
             "InformationRegisters": "РегистрСведений",
             "AccumulationRegisters": "РегистрНакопления",
             "InformationCalculators": "Калькулятор",
             "ChartsOfAccounts": "ПланСчетов",
             "ChartsOfCalculationTypes": "ПланВидовРасчета",
             "ChartsOfCharacteristicTypes": "ПланВидовХарактеристик",
             "BusinessProcesses": "БизнесПроцесс", "Tasks": "Задача",
             "Constants": "Константа", "Enums": "Перечисление",
             "Reports": "Отчёт", "DataProcessors": "Обработка",
             "SettingsStorages": "ХранилищеНастроек",
             "WebServicePublishers": "ОпубликованныйВебСервис",
             "CommonForms": "ОбщаяФорма", "CommonTemplates": "ОбщийМакет",
             "Roles": "Роль", "Styles": "Стиль", "InterfaceSet": "Интерфейсы",
             "FunctionalOptions": "ФункциональнаяОпция",
             "FunctionalOptionsParameters": "ПараметрыФункцОпций",
             "DefinedTypes": "ОпределяемыйТип",
             "CommonAttributes": "ОбщийРеквизит",
             "CommonTables": "ОбщаяТаблица", "SessionParameters": "ПараметрыСеанса",
             "ExternalDataSources": "ВнешнийИсточникДанных"}
ROLE_RU = {"object": "модуль объекта", "manager": "модуль менеджера",
           "form": "модуль формы", "command": "модуль команды",
           "ManagerModule": "модуль менеджера", "ManagerModule.bsl": "модуль менеджера"}


def iter_bsl(cf_root: Path):
    """Все .bsl выгрузки (для графа). Общие формы/макеты НЕ пропускаем:
    своих экспортных API они не задают, но вызывают общий модуль — без них
    граф теряет целые пласты рёбер (ложные «мёртвые» в deadapi, недобор в
    callers/impact)."""
    skip = {"ConfigurationDef", "CSS", "Pictures", "Style"}
    for md in sorted(cf_root.iterdir()):
        if not md.is_dir() or md.name in skip:
            continue
        yield from sorted(f for f in md.rglob("*.bsl"))


def module_of(rel: Path):
    """(ключ модуля, метка для человека) по пути файла."""
    p = rel.parts
    if p[0] == "CommonModules":
        return p[1], f"ОбщийМодуль.{p[1]}"
    obj = p[1] if len(p) > 1 else ""
    base = MDTYPE_RU.get(p[0], p[0])
    if "Forms" in p:
        idx = p.index("Forms")
        form = p[idx + 1] if len(p) > idx + 1 else "?"
        return f"{p[0]}.{obj}.form.{form}", f"{base}.{obj}.Форма.{form}"
    if "Commands" in p:
        return f"{p[0]}.{obj}.command", f"{base}.{obj}.Команда"
    role = {"ManagerModule.bsl": "manager", "ObjectModule.bsl": "object",
            "Module.bsl": "object", "Form.bsl": "form"}.get(rel.name, "object")
    return f"{p[0]}.{obj}.{role}", f"{base}.{obj}.{ROLE_RU.get(role, role)}"


def _open_db(idir: Path) -> sqlite3.Connection:
    idir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(idir / "calls.db"))
    con.executescript("""
    CREATE TABLE IF NOT EXISTS defs(
      module TEXT, mlabel TEXT, name TEXT, name_lc TEXT,
      file TEXT, line INT, exported INT);
    CREATE TABLE IF NOT EXISTS edges(
      caller_module TEXT, cmlabel TEXT, caller_method TEXT,
      callee_module TEXT, callee_method TEXT, callee_name_lc TEXT,
      file TEXT, line INT, kind TEXT);
    CREATE INDEX IF NOT EXISTS ix_defs_name ON defs(name_lc);
    CREATE INDEX IF NOT EXISTS ix_edges_callee ON edges(callee_name_lc);
    CREATE INDEX IF NOT EXISTS ix_edges_caller ON edges(caller_module);
    CREATE INDEX IF NOT EXISTS ix_edges_file ON edges(file);
    """)
    return con


def _exported(lines, i):
    """Экспорт в заголовке: до `(` (`Экспорт Функция`), в параметрах (многострочные
    заголовки) или ПОСЛЕ закрывающей `)` (`Функция Имя(П) Экспорт`) — поэтому
    сканируем весь заголовок до сбалансированной скобки, а не отрезок до первой `)`."""
    depth = 0
    opened = False
    seg = []
    for ln in lines[i:i + 15]:
        seg.append(ln)
        for ch in ln:
            if ch == "(":
                depth += 1
                opened = True
            elif ch == ")":
                depth -= 1
        if opened and depth <= 0:
            break
    return bool(re.search(r"Экспорт", "\n".join(seg), re.IGNORECASE))


def scan_file(path: Path, cf_root: Path, common_mods: set):
    """-> (defs [(name, line, exported)], edges [(caller, callee_mod, callee, line, kind)])"""
    rel = path.relative_to(cf_root)
    mkey, mlabel = module_of(rel)
    text = read_bsl(path)
    lines = text.splitlines()

    def_names = set()
    defs = []
    for i, line in enumerate(lines):
        m = RE_DEF.match(line)
        if m:
            name = m.group("name")
            defs.append((name, i + 1, _exported(lines, i)))
            def_names.add(name)

    edges = []
    cur = ""
    depth = 0
    pend_vmesto = None
    in_block_comment = False
    for i, line in enumerate(lines):
        m_start = RE_DEF.match(line)
        if m_start:
            depth += 1
            if depth == 1:
                cur = m_start.group("name")
        if RE_END.match(line):
            depth -= 1
            if depth <= 0:
                cur = ""
                depth = 0

        if pend_vmesto is not None and m_start:
            edges.append((m_start.group("name"), mkey, pend_vmesto, i + 1, "override"))
            pend_vmesto = None

        code = line
        if "/*" in code or in_block_comment:  # многострочный комментарий
            out, j = [], code
            while True:
                if in_block_comment:
                    end = j.find("*/")
                    if end < 0:
                        j = ""
                        break
                    j = j[end + 2:]
                    in_block_comment = False
                a, b = j.find("/*"), 0
                if a < 0:
                    out.append(j)
                    break
                out.append(j[:a])
                j = j[a + 2:]
                in_block_comment = True
            code = "".join(out)
        code = RE_COMMENT.sub("", code)
        code_nostr = RE_STRING.sub('""', code)

        for mm in RE_QUAL.finditer(code_nostr):
            mod, fn = mm.group(1), mm.group(2)
            if mod in common_mods:
                edges.append((cur, mod, fn, i + 1, "qualified"))
        for mm in RE_LOCAL.finditer(code_nostr):
            fn = mm.group(1)
            if fn in def_names:
                edges.append((cur, mkey, fn, i + 1, "local"))
        for mm in RE_GETMOD.finditer(line):
            mod, fn = mm.group(1), mm.group(2)
            if mod in common_mods:
                edges.append((cur, mod, fn, i + 1, "dynamic"))
        for mm in RE_EVAL.finditer(line):
            for qm in RE_QUAL.finditer(mm.group(1)):
                if qm.group(1) in common_mods:
                    edges.append((cur, qm.group(1), qm.group(2), i + 1, "dynamic"))
        if RE_VMESTO.search(code):
            pend_vmesto = RE_VMESTO.search(code).group(1)
    return mkey, mlabel, defs, edges


def sync_calls(cf_root: Path, idir: Path, batch=200, progress=print, rebuild=False):
    """Инкрементальная синхронизация графа вызовов. rebuild=True — полный
    пересбор defs/edges (после правки парсера: хэши файлов не менялись)."""
    state = load_state(idir)
    files = list(iter_bsl(cf_root))
    common_mods = {d.name for d in (cf_root / "CommonModules").iterdir()
                   if d.is_dir()} if (cf_root / "CommonModules").exists() else set()

    changed, hashes = [], {}
    for f in files:
        rel = f.relative_to(cf_root).as_posix()
        key = f"{SCOPE}::{rel}"
        h = _sha(f)
        hashes[key] = h
        if rebuild or state["files"].get(key) != h:
            changed.append((key, rel, f))
    removed = [k for k in list(state["files"])
               if k.startswith(f"{SCOPE}::") and k not in hashes]
    progress(f"{SCOPE}: файлов {len(files)}, изменились {len(changed)}, удалены {len(removed)}"
             + (" [ПЕРЕСБОРКА]" if rebuild else ""))
    if not changed and not removed:
        return 0

    con = _open_db(idir)
    if rebuild:
        con.execute("DELETE FROM defs")
        con.execute("DELETE FROM edges")
        con.commit()
    for k in removed:
        rel = k.split("::", 1)[1]
        con.execute("DELETE FROM defs WHERE file=?", (rel,))
        con.execute("DELETE FROM edges WHERE file=?", (rel,))
        state["files"].pop(k, None)
    con.commit()

    t0 = time.time()
    n_edges = 0
    for i in range(0, len(changed), batch):
        part = changed[i:i + batch]
        for key, rel, f in part:
            con.execute("DELETE FROM defs WHERE file=?", (rel,))
            con.execute("DELETE FROM edges WHERE file=?", (rel,))
            try:
                mkey, mlabel, defs, edges = scan_file(f, cf_root, common_mods)
            except Exception as e:
                progress(f"  !! {rel}: {e}")
                continue
            con.executemany(
                "INSERT INTO defs VALUES(?,?,?,?,?,?,?)",
                [(mkey, mlabel, d[0], d[0].lower(), rel, d[1], int(d[2]))
                 for d in defs])
            con.executemany(
                "INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,?)",
                [(mkey, mlabel, c[0], c[1], c[2], c[2].lower(), rel, c[3], c[4])
                 for c in edges])
            n_edges += len(edges)
            state["files"][key] = hashes[key]
        con.commit()
        save_state(idir, state)
        progress(f"  [{min(i + batch, len(changed))}/{len(changed)}] "
                 f"+{n_edges} рёбер, {time.time() - t0:.0f}с")
    con.close()
    return n_edges


# ---------- запросы ----------

def _db(idir: Path) -> sqlite3.Connection:
    f = idir / "calls.db"
    if not f.exists():
        raise ValueError("граф вызовов не построен: 1c-kb sync --scope calls")
    return sqlite3.connect(f"file:{f}?mode=ro", uri=True)


def q_callers(idir: Path, name: str, limit=40):
    con = _db(idir)
    lc = name.lower()
    defs = con.execute(
        "SELECT module, mlabel, file, line, exported FROM defs WHERE name_lc=?",
        (lc,)).fetchall()
    rows = con.execute(
        "SELECT cmlabel, caller_method, callee_module, callee_method, kind, "
        " COUNT(*) n, MIN(file || ':' || line) ex FROM edges WHERE callee_name_lc=? "
        "GROUP BY cmlabel, caller_method, callee_module, callee_method, kind "
        "ORDER BY n DESC LIMIT ?", (lc, limit)).fetchall()
    con.close()
    return defs, rows


def q_overrides(idir: Path, name: str):
    con = _db(idir)
    lc = name.lower()
    defs = con.execute(
        "SELECT module, mlabel, file, line, exported FROM defs "
        "WHERE name_lc=? ORDER BY module", (lc,)).fetchall()
    direct = con.execute(
        "SELECT cmlabel, caller_method, file, line FROM edges "
        "WHERE callee_name_lc=? AND kind='override' ORDER BY file", (lc,)).fetchall()
    con.close()
    return defs, direct


def q_callees(idir: Path, module: str, limit=60):
    """Что вызывает модуль (имя общего модуля или префикс ключа)."""
    con = _db(idir)
    row = con.execute(
        "SELECT callee_module, callee_method, kind, COUNT(*) n, "
        " MIN(file || ':' || line) ex FROM edges "
        "WHERE caller_module=? OR caller_module LIKE ? "
        "GROUP BY 1,2,3 HAVING callee_module <> caller_module ORDER BY n DESC LIMIT ?",
        (module, module + ".%", limit)).fetchall()
    con.close()
    return row


def q_impact(idir: Path, name: str, depth=3, max_nodes=20000):
    """Blast radius: транзитивное замыкание графа вызовов от метода.

    Обратный BFS от всех определений «name»: узел = (модуль, метод), расстояние
    = число шагов «кто вызывает». -> (defs, nodes, truncated), где nodes — список
    (dist, cmlabel, module, method, kind, example), отсортирован по расстоянию;
    truncated=True — замыкание обрезано на max_nodes (реальное влияние шире).
    """
    con = _db(idir)
    lc = name.lower()
    defs = con.execute(
        "SELECT module, mlabel, file, line, exported FROM defs WHERE name_lc=?",
        (lc,)).fetchall()
    con.close()
    seeds = {(m, lc) for m, *_ in defs}
    if not seeds:
        return defs, [], False

    con = _db(idir)
    nodes = {}                      # (module, method_lc) -> row-кортеж
    frontier = set(seeds)
    for dist in range(1, depth + 1):
        names = sorted({n for _, n in frontier})
        nxt = set()
        for i in range(0, len(names), 500):
            part = names[i:i + 500]
            ph = ",".join("?" * len(part))
            rows = con.execute(
                f"SELECT callee_module, callee_name_lc, caller_module, cmlabel, "
                f"       caller_method, kind, MIN(file || ':' || line) "
                f"FROM edges WHERE callee_name_lc IN ({ph}) "
                f"GROUP BY 1,2,3,4,5,6", part).fetchall()
            for cmod, cnlc, amod, amlabel, ameth, kind, ex in rows:
                if (cmod, cnlc) not in frontier:
                    continue
                node = (amod, (ameth or "").lower())
                if node in seeds or node in nodes:
                    continue
                nodes[node] = (dist, amlabel, amod, ameth, kind, ex)
                if ameth:           # код модуля при загрузке дальше не разворачиваем
                    nxt.add(node)
        frontier = nxt
        if not frontier or len(nodes) >= max_nodes:
            break
    con.close()
    truncated = len(nodes) >= max_nodes and bool(frontier)
    out = sorted(nodes.values(), key=lambda r: (r[0], r[1], r[3].lower()))
    return defs, out[:max_nodes], truncated


# конвенционные имена обработчиков ПРЦ — их вызывает движок расчётов по имени
PRC_HANDLERS = {"рассчитать", "начатьновыйпериодрасчета", "установитьнейтрацию"}


def q_deadapi(idir: Path, module: str = "", include_hooks=False, limit=200):
    """Мёртвый API: экспортные методы общих модулей без единого вызова в графе.

    Исключаются точки входа платформы (их никто не вызывает статически):
    хуки *Переопределяемый, модули *ОбновлениеИнформационнойБазы и конвенционные
    обработчики ПРЦ. -> (dead [(module, name, file, line)], n_exported_total,
    n_dead_total).
    Кэйвоты: вызовы из внешних обработок/расширений и не-литеральный Вычислить
    в графе не видны.
    """
    con = _db(idir)
    where = ["d.exported = 1", "d.module NOT LIKE '%.%'",
             "NOT EXISTS (SELECT 1 FROM edges e "
             " WHERE e.callee_name_lc = d.name_lc AND e.callee_module = d.module)"]
    args = []
    if not include_hooks:
        ph = ",".join("?" * len(PRC_HANDLERS))
        where.append("(d.module NOT LIKE '%Переопределяем%' "
                     "AND d.module NOT LIKE '%ОбновлениеИнформационнойБазы%' "
                     "AND d.name_lc NOT IN (" + ph + "))")
        args += sorted(PRC_HANDLERS)
    if module:
        where.append("d.module LIKE ?")
        args.append(f"%{module}%")
    total = con.execute(
        "SELECT COUNT(*) FROM defs d WHERE d.exported=1 AND d.module NOT LIKE '%.%'",
        ()).fetchone()[0]
    rows = con.execute(
        f"SELECT d.module, d.name, d.file, d.line FROM defs d WHERE {' AND '.join(where)} "
        f"ORDER BY d.module, d.name", args).fetchall()
    con.close()
    return rows[:limit], total, len(rows)


def fmt_deadapi(rows, total, dead_total, module, limit) -> str:
    filt = f" (фильтр: {module})" if module else ""
    more = f" из {dead_total}" if dead_total > len(rows) else ""
    out = [f"Мёртвый API{filt}: не вызывает никто {len(rows)}{more} "
           f"экспортных методов общих модулей (всего экспортных {total})"]
    out.append("  вне учёта: хуки *Переопределяемый, *ОбновлениеИнформационнойБазы, "
               "обработчики ПРЦ; не видны вызовы из внешних обработок/расширений "
               "и не-литерального Вычислить")
    cur = None
    shown = 0
    for mod, name, file, line in rows:
        if shown >= limit:
            out.append("  … и ещё")
            break
        if mod != cur:
            out.append(f"[{mod}]")
            cur = mod
        out.append(f"  {name}()  — {file}:{line}")
        shown += 1
    if not rows:
        out.append("  — мёртвых методов не найдено")
    return "\n".join(out)


def _vertex(mlabel: str) -> str:
    """Метаданный «vertex» модуля: ОбщийМодуль.X / Справочник.Номенклатура."""
    p = mlabel.split(".")
    return ".".join(p[:2]) if len(p) >= 2 else mlabel


def fmt_impact(name, defs, rows, depth=3, limit=80, truncated=False) -> str:
    if not defs:
        return (f"«{name}»: нет определений с таким именем — зона поражения "
                f"не вычислима (проверь имя по kb_callers)")
    if not rows:
        return f"Зона поражения «{name}»: ноль — статических вызовов не найдено"
    per_dist = {}
    for r in rows:
        per_dist[r[0]] = per_dist.get(r[0], 0) + 1
    vert = {}
    for dist, mlabel, mod, meth, kind, ex in rows:
        v = _vertex(mlabel)
        c = vert.setdefault(v, [0, 9])
        c[0] += 1
        c[1] = min(c[1], dist)
    plus = "+" if truncated else ""
    out = [f"Зона поражения «{name}» (глубина до {depth}): "
           f"затронуто {plus}{len(rows)} модуль-методов в {plus}{len(vert)} объектах"]
    if truncated:
        out.append("  ВНИМАНИЕ: замыкание обрезано (20000 узлов) — имя слишком "
                   "горячее/перегруженное, реальная зона шире")
    out.append("  по расстоянию: " +
               ", ".join(f"д{d}={per_dist[d]}" for d in sorted(per_dist)))
    if vert:
        top = sorted(vert.items(), key=lambda kv: (-kv[1][0], kv[1][1]))[:12]
        out.append("\nСильнее всего затронуты (объект: методов, мин. расстояние):")
        for v, (cnt, d) in top:
            out.append(f"  {v:50.50} {cnt:5}  д{d}")
    shown = 0
    out.append(f"\nКто зависит (до {limit}):")
    cur_dist = 0
    for dist, mlabel, mod, meth, kind, ex in rows:
        if shown >= limit:
            out.append(f"  … и ещё {len(rows) - shown}")
            break
        if dist != cur_dist:
            out.append(f"  — расстояние {dist} —")
            cur_dist = dist
        k = {"qualified": "", "dynamic": " ⚡динамич.", "local": " (внутри модуля)",
             "override": " [ВМЕСТО]"}[kind]
        out.append(f"  д{dist} {mlabel}" + (f".{meth}()" if meth else " (код модуля)")
                   + f"{k}   {ex}")
        shown += 1
    return "\n".join(out)


def fmt_callers(name, defs, rows) -> str:
    out = [f"Определения «{name}» ({len(defs)}):"]
    for d in defs[:15]:
        star = "Экспорт" if d[4] else "     "
        out.append(f"  {star} {d[1]}  — {d[2]}:{d[3]}")
    if len(defs) > 15:
        out.append(f"  … и ещё {len(defs) - 15}")
    if not defs:
        out.append("  — нет определений с таким именем")
    out.append(f"\nКто вызывает ({len(rows)} мест вызова):")
    for mlabel, meth, cmod, cmeth, kind, n, ex in rows:
        where = f"{mlabel}" + (f".{meth}()" if meth else " (код модуля)")
        k = {"qualified": "", "dynamic": " ⚡динамич.", "local": " (внутри модуля)",
             "override": " [ВМЕСТО]"}[kind]
        out.append(f"  {n:>4}× {where} → {cmod}.{cmeth}(){k}   {ex}")
    if not rows:
        out.append("  — статических вызовов не найдено (возможен динамический "
                   "вызов через Переопределяемые-модули/Вычислить)")
    return "\n".join(out)


def fmt_overrides(name, defs, direct) -> str:
    out = [f"Определения «{name}» в модулях ({len(defs)}):"]
    for d in defs:
        star = "Экспорт" if d[4] else "     "
        hook = "  ← похож на хук (Переопределяемый)" if "ереопределяем" in d[0] else ""
        out.append(f"  {star} {d[1]}  — {d[2]}:{d[3]}{hook}")
    if direct:
        out.append(f"\nПрямые подмены &Вместо ({len(direct)}):")
        for mlabel, meth, file, line in direct:
            out.append(f"  {mlabel}.{meth}()  — {file}:{line}")
    if not defs and not direct:
        out.append("  — не найдено")
    return "\n".join(out)


def fmt_callees(module, rows) -> str:
    if not rows:
        return f"«{module}» никуда не вызывает (или такой модуль не найден)"
    out = [f"Куда вызывает «{module}» ({len(rows)} целей):"]
    for cmod, cmeth, kind, n, ex in rows:
        k = {"qualified": "", "dynamic": " ⚡динамич.", "local": "", "override": " [ВМЕСТО]"}[kind]
        out.append(f"  {n:>4}× {cmod}.{cmeth}(){k}   {ex}")
    return "\n".join(out)
