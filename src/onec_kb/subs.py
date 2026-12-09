# -*- coding: utf-8 -*-
"""Подсистемы: карта подсистема↔объекты из XML подсистем выгрузки.

Хранение: sqlite <index>/subs.db (таблица subs), полная пересборка — дешёвая.
Content содержит ссылки вида «Справочник.Номенклатура»; вложенные подсистемы
из ChildObjects закатываются в родительские.
"""
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

RU2MD = {"Catalog": "Catalogs", "Document": "Documents",
         "InformationRegister": "InformationRegisters",
         "AccumulationRegister": "AccumulationRegisters",
         "ChartOfAccounts": "ChartsOfAccounts",
         "ChartOfCalculationTypes": "ChartsOfCalculationTypes",
         "ChartOfCharacteristicTypes": "ChartsOfCharacteristicTypes",
         "BusinessProcess": "BusinessProcesses", "Task": "Tasks",
         "Constant": "Constants", "Enum": "Enums", "Report": "Reports",
         "DataProcessor": "DataProcessors", "DocumentJournal": "DocumentJournals",
         "CommonModule": "CommonModules", "CommonForm": "CommonForms",
         "CommonTemplate": "CommonTemplates", "Role": "Roles",
         "Style": "Styles", "SessionParameter": "SessionParameters",
         "FunctionalOption": "FunctionalOptions",
         "DefinedType": "DefinedTypes", "FilterCriterion": "FilterCriteria",
         "WebService": "WebServices", "InformationOfRecorder": "RecordIndependence"}

NS = {"md": "http://v8.1c.ru/8.3/MDClasses", "xr": "http://v8.3/xcf/readable",
      "v8": "http://v8.1c.ru/8.1/data/core"}


def _synonym_ru(props) -> str:
    for item in props.findall(".//{*}Synonym/{*}item"):
        lang = (item.findtext("{*}lang", "") or "").lower()
        if lang.startswith("ru"):
            return (item.findtext("{*}content", "") or "").strip()
    return ""


def _parse_file(f: Path):
    root = ET.fromstring(f.read_text(encoding="utf-8", errors="replace"))
    sub = root.find(".//{*}Subsystem")
    if sub is None:
        return None
    props = sub.find("{*}Properties")
    name = (props.findtext("{*}Name", "") or "").strip()
    syn = _synonym_ru(props)
    objs = []
    for it in props.findall("{*}Content/{*}Item"):
        ref = (it.text or "").strip()
        if "." not in ref:
            continue
        ru, obj = ref.split(".", 1)
        objs.append((RU2MD.get(ru, ru), obj))
    children = [(e.text or "").strip()
                for e in sub.findall("{*}ChildObjects/{*}Subsystem")]
    return name, syn, children, objs


def build_subsystems(cf_root: Path, idir: Path, progress=print):
    d = cf_root / "Subsystems"
    if not d.exists():
        progress("подсистем нет (нет каталога Subsystems)")
        return 0
    parsed = {}
    for f in sorted(d.rglob("*.xml")):
        # файлы-описания подсистем: <d>/X.xml и <d>/…/Subsystems/X.xml
        rel = f.relative_to(d)
        ok = (str(rel.parent) == "." or rel.parent.name == "Subsystems")
        if not ok:
            continue
        try:
            got = _parse_file(f)
        except ET.ParseError as e:
            progress(f"  !! {f.name}: {e}")
            continue
        if got:
            parsed[got[0]] = got

    def objects_of(name, seen=None):
        seen = seen or set()
        if name in seen or name not in parsed:
            return set()
        seen.add(name)
        own = set(parsed[name][3])
        for ch in parsed[name][2]:
            own |= objects_of(ch, seen)
        return own

    idir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(idir / "subs.db"))
    con.executescript("DROP TABLE IF EXISTS subs; CREATE TABLE subs("
                      "name TEXT, synonym TEXT, obj TEXT, obj_lc TEXT, mdtype TEXT);"
                      "CREATE TABLE IF NOT EXISTS subs_names(name TEXT, synonym TEXT);")
    rows = []
    for name in parsed:
        syn = parsed[name][1]
        con.execute("INSERT INTO subs_names VALUES(?,?)", (name, syn))
        for md, obj in objects_of(name):
            rows.append((name, syn, obj, obj.lower(), md))
    con.executemany("INSERT INTO subs VALUES(?,?,?,?,?)", rows)
    con.commit()
    n = len(parsed)
    con.close()
    progress(f"подсистем: {n}, связей подсистема↔объект: {len(rows)}")
    return len(rows)


def _db(idir: Path) -> sqlite3.Connection:
    f = idir / "subs.db"
    if not f.exists():
        raise ValueError("подсистемы не построены: 1c-kb sync --cards "
                         "(или 1c-kb init заново)")
    return sqlite3.connect(f"file:{f}?mode=ro", uri=True)


def resolve(idir: Path, name: str):
    """имя или синоним подсистемы (без учёта регистра) -> точное имя."""
    con = _db(idir)
    rows = con.execute("SELECT name, synonym FROM subs_names").fetchall()
    con.close()
    lc = name.strip().lower()
    for n, s in rows:
        if n.lower() == lc or (s and s.lower() == lc):
            return n
    return None


def object_keys(idir: Path, name: str) -> set:
    """{(mdtype.obj).lower()} — содержимое подсистемы."""
    con = _db(idir)
    rows = con.execute("SELECT mdtype, obj FROM subs WHERE name=?", (name,)).fetchall()
    con.close()
    return {f"{md}.{o}".lower() for md, o in rows}


def subsystems_of(idir: Path, obj_name: str):
    con = _db(idir)
    rows = con.execute("SELECT DISTINCT name FROM subs WHERE obj_lc=? ORDER BY name",
                       (obj_name.lower(),)).fetchall()
    con.close()
    return [r[0] for r in rows]


def list_subs(idir: Path):
    con = _db(idir)
    rows = con.execute(
        "SELECT n.name, n.synonym, COUNT(s.name) FROM subs_names n "
        "LEFT JOIN subs s ON s.name=n.name GROUP BY n.name ORDER BY n.name").fetchall()
    con.close()
    return rows


def sub_objects(idir: Path, name: str):
    con = _db(idir)
    rows = con.execute("SELECT mdtype, obj FROM subs WHERE name=? "
                       "ORDER BY mdtype, obj", (name,)).fetchall()
    con.close()
    return rows
