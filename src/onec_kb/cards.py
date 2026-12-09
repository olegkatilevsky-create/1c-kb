# -*- coding: utf-8 -*-
"""Карточки метаданных конфигурации (XML выгрузки) в чанки.

Формат flat-v8: <MetaDataObject><Catalog><Properties>...; объекты —
каталог (Documents/X/X.xml) или плоский файл (Enums/X.xml).
"""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_BODY = 2800
_LOWER = "абвгдеёжзийклмнопрстуфхцчшщъыьэюяa-z"
_UPPER = "А-ЯЁA-Z"

MDTYPES = {
    "Catalogs": "Справочник",
    "Documents": "Документ",
    "InformationRegisters": "Регистр сведений",
    "AccumulationRegisters": "Регистр накопления",
    "AccountingRegisters": "Регистр бухгалтерии",
    "CalculationRegisters": "Регистр расчёта",
    "ChartsOfAccounts": "План счетов",
    "ChartsOfCharacteristicTypes": "План видов характеристик",
    "ChartsOfCalculationTypes": "План видов расчёта",
    "Constants": "Константа",
    "Enums": "Перечисление",
    "DataProcessors": "Обработка",
    "Reports": "Отчёт",
    "DocumentJournals": "Журнал документов",
    "BusinessProcesses": "Бизнес-процесс",
    "Tasks": "Задача",
    "ExchangePlans": "План обмена",
    "InformationCollectors": "Сборщик сведений",
    "Functions": "Функция",
}


def decompound(s: str) -> str:
    s = re.sub(rf"(?<=[{_LOWER}])(?=[{_UPPER}])", " ", s)
    s = re.sub(rf"(?<=[{_UPPER}])(?=[{_UPPER}][{_LOWER}])", " ", s)
    return s


def tag(el):
    return el.tag.split("}")[-1]


def direct(el, name):
    return [c for c in el if tag(c) == name]


def _descendants(el):
    for c in el:
        yield c
        yield from _descendants(c)


def find_all(el, path):
    parts = path.split("/")
    current = [el]
    for p in parts:
        current = [cc for c in current for cc in _descendants(c)
                   if tag(cc) == p]
    return current


def _p(el):
    pr = direct(el, "Properties")
    return pr[0] if pr else el


def prop_name(el):
    n = direct(_p(el), "Name")
    return n[0].text.strip() if n and n[0].text else ""


def prop_type(el):
    out = []
    for tr in find_all(_p(el), "Type/TypeRef"):
        tn = tr.get("TypeName") if tr.get("TypeName") else (tr.text or "")
        if tn:
            out.append(tn.replace(" ", ""))
        if len(out) >= 3:
            break
    if not out:
        for t in find_all(_p(el), "Type/Type"):
            if t.text:
                out.append(t.text.strip())
            break
    return "|".join(out[:3]) if out else ""


def localized(el):
    for c in _descendants(el):
        if tag(c).lower() == "content" and c.text:
            return c.text.strip()
    return ""


def prop_value(props, name):
    for p in direct(props, name):
        loc = localized(p)
        if loc:
            return loc
        if p.text and p.text.strip():
            return p.text.strip()
    return ""


def prop_true(props, name):
    p = direct(props, name)
    return bool(p and p[0].text and p[0].text.strip().lower() == "true")


def child_props(obj, eltag):
    co = direct(obj, "ChildObjects")
    if not co:
        return []
    return [c for c in co[0] if tag(c) == eltag]


def make_card(obj_path: Path, mdtype: str, ru: str):
    name = obj_path.stem
    xml = obj_path if obj_path.suffix == ".xml" else obj_path / (obj_path.name + ".xml")
    if not xml.exists():
        return None
    try:
        root = ET.fromstring(xml.read_text(encoding="utf-8", errors="replace"))
    except ET.ParseError:
        return None
    inner = direct(root, "Properties")
    if not inner:
        kids = [c for c in root if len(list(c)) > 0]
        root = kids[0] if kids else root
    props = direct(root, "Properties")
    props = props[0] if props else root
    syn = prop_value(props, "Synonym") or prop_value(props, "Description")
    desc = prop_value(props, "Description")
    extra = []
    if prop_true(props, "Hierarchical"):
        extra.append("иерархический")

    def fmt_props(plist, show_type=True, limit=60):
        items = []
        for p in plist[:limit]:
            nm = prop_name(p)
            if not nm:
                continue
            if show_type:
                t = prop_type(p)
                items.append(f"{nm} ({t})" if t else nm)
            else:
                items.append(nm)
        return ", ".join(items)

    sections = []
    # ТЧ раньше реквизитов: при обрезке MAX_BODY они важнее
    tsc = child_props(root, "TabularSection")
    if tsc:
        ts_desc = []
        for ts in tsc[:20]:
            nm = prop_name(ts)
            sub_names = [prop_name(sp) for sp in child_props(ts, "Attribute")[:12]]
            sub_names = [x for x in sub_names if x]
            ts_desc.append(f"{nm} [{', '.join(sub_names)}]" if sub_names else nm)
        sections.append(("Табличные части", "; ".join(ts_desc)))
    attrs = child_props(root, "Attribute") + child_props(root, "StandardAttribute")
    if attrs:
        sections.append(("Реквизиты", fmt_props(attrs)))
    dims = child_props(root, "Dimension")
    if dims:
        sections.append(("Измерения", fmt_props(dims)))
    res = child_props(root, "Resource")
    if res:
        sections.append(("Ресурсы", fmt_props(res, show_type=False)))
    ev = child_props(root, "EnumValue")
    if ev:
        sections.append(("Значения", fmt_props(ev, show_type=False)))
    ct = child_props(root, "CalculationType")
    if ct:
        sections.append(("Виды расчёта", fmt_props(ct, show_type=False)))
    if extra:
        sections.append(("Свойства", ", ".join(extra)))

    text = " ".join(f"{lbl}: {val}" for lbl, val in sections)[:MAX_BODY + 400]
    body = " ".join(f"{lbl}: {val}" for lbl, val in sections)[:MAX_BODY]
    short = [f"{ru} {decompound(name)}."]
    if syn and syn != name:
        short.append(f"Синоним: {syn}.")
    if desc:
        short.append(f"Описание: {desc}.")
    return {
        "id": f"META/{mdtype}/{name}",
        "object": name, "mdtype": mdtype, "module": "метаданные",
        "module_path": f"{mdtype}/{name}/{name}.xml",
        "name": name, "kind": "card", "exported": False, "directives": "",
        "signature": f"{ru} {name}",
        "doc": f"{decompound(name)}. "
               + (f"Синоним: {syn}. " if syn and syn != name else "")
               + (f"Описание: {desc}" if desc else ""),
        "text": text, "embed": " ".join(short), "body": body,
        "region": "", "context": f"Метаданные: {mdtype}.{name}",
    }


def iter_cards(cf_root: Path):
    for mdtype, ru in MDTYPES.items():
        d = cf_root / mdtype
        if not d.is_dir():
            continue
        for od in sorted(d.iterdir()):
            if od.is_dir() and not od.name.startswith("."):
                c = make_card(od, mdtype, ru)
            elif od.suffix == ".xml" and od.name != mdtype + ".xml":
                c = make_card(od, mdtype, ru)
            else:
                c = None
            if c:
                yield c
