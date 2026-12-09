# -*- coding: utf-8 -*-
"""Извлечение методов из модулей 1C (.bsl выгрузки) в чанки.

Чанк = метод (Функция/Процедура): модуль, экспортность, директивы,
доки // Параметры:, #Область, сигнатура, тело (обрезано).
"""
import re
from pathlib import Path

MAX_BODY = 3500

RE_METHOD = re.compile(
    r"^\s*(?P<exp>Экспорт\s*)?(?P<kw>Функция|Процедура)\s+(?P<name>[А-Яа-яЁёA-Za-z_][А-Яа-яЁёA-Za-z0-9_]*)\s*\((?P<params>[^)]*)\)(?P<tail>.*)",
    re.IGNORECASE | re.UNICODE,
)
RE_REGION = re.compile(r"^\s*#Область\s*(?P<name>[А-Яа-яЁёA-Za-z_][А-Яа-яЁёA-Za-z0-9_]*)?", re.IGNORECASE)
RE_START = re.compile(r"^\s*(Функция|Процедура)\b", re.IGNORECASE)
RE_END = re.compile(r"^\s*(КонецФункции|КонецПроцедуры)\b", re.IGNORECASE)

_FLAGS = [("КлиентСерверПовтИсп", "клиент-сервер, повторно"),
          ("КлиентСервер", "клиент-сервер"),
          ("ПолныеПрава", "полные права"),
          ("ВызовСервера", "вызов сервера"),
          ("ВызовСервераПовтИсп", "вызов сервера, повторно"),
          ("НаКлиенте", "на клиенте"),
          ("НаСервере", "на сервере"),
          ("ПовышеннаяПроизводительность", "повыш. производительность")]


def read_bsl(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def module_kind(rel: Path):
    parts = rel.parts
    mdtype = parts[0]
    obj = parts[1] if len(parts) > 1 else ""
    if "Forms" in parts:
        idx = parts.index("Forms")
        form = parts[idx + 1] if len(parts) > idx + 1 else ""
        return f"модуль формы {form}", obj, mdtype
    if "Templates" in parts:
        return "модуль макета", obj, mdtype
    if mdtype == "CommonModules":
        return "общий модуль", obj, mdtype
    mapping = {"Module.bsl": "модуль объекта",
               "ManagerModule.bsl": "модуль менеджера",
               "ObjectModule.bsl": "модуль объекта",
               "Form.bsl": "модуль формы"}
    return mapping.get(rel.name, f"модуль ({rel.name})"), obj, mdtype


def module_flags(rel: Path, cf_root: Path) -> str:
    xml = cf_root / rel.parts[0] / rel.parts[1] / (rel.parts[1] + ".xml")
    if not xml.exists():
        return ""
    try:
        x = xml.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    got = [label for tag, label in _FLAGS if f"<{tag}>true" in x]
    return ", ".join(got)


def parse_module(path: Path, cf_root: Path):
    kind, obj, mdtype = module_kind(path.relative_to(cf_root))
    rel = path.relative_to(cf_root)
    lines = read_bsl(path).splitlines()

    chunks = []
    doc_buf, dir_buf, pend_export = [], [], False
    region_stack = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        s = line.strip()
        low = s.lower()
        if low.startswith("#область"):
            m = RE_REGION.match(line)
            region_stack.append(m.group("name") if m and m.group("name") else "")
        elif low.startswith("#конецобласти"):
            if region_stack:
                region_stack.pop()
        if RE_START.match(line):
            m = RE_METHOD.match(line)
            if m:
                depth, j, body = 0, i, []
                while j < n:
                    if RE_START.match(lines[j]):
                        depth += 1
                    if RE_END.match(lines[j]):
                        depth -= 1
                    body.append(lines[j])
                    if depth == 0 and j > i:
                        break
                    j += 1
                body_txt = "\n".join(body[1:-1]) if len(body) > 2 else ""
                if len(body_txt) > MAX_BODY:
                    body_txt = body_txt[:MAX_BODY] + "\n... [обрезано]"
                doc = "\n".join(doc_buf)[:700]
                exported = (pend_export or bool((m.group("exp") or "").strip())
                            or "экспорт" in (m.group("tail") or "").lower())
                ctx = (f"Общий модуль «{obj}»" if kind == "общий модуль"
                       else f"«{obj}». {kind}")
                if mdtype == "CommonModules":
                    flags = module_flags(rel, cf_root)
                    if flags:
                        ctx += f" ({flags})"
                chunks.append({
                    "id": f"{rel.as_posix()}#{m.group('name').lower()}#{len(chunks)}",
                    "object": obj, "mdtype": mdtype, "module": kind,
                    "module_path": rel.as_posix(),
                    "name": m.group("name"),
                    "kind": m.group("kw").capitalize(),
                    "exported": exported,
                    "directives": " ".join(dir_buf),
                    "signature": f"{m.group('kw').capitalize()} {m.group('name')}({m.group('params').strip()})",
                    "doc": doc, "body": body_txt,
                    "region": next((r for r in reversed(region_stack) if r), ""),
                    "context": ctx,
                })
                doc_buf, dir_buf, pend_export = [], [], False
                i = j + 1
                continue
        elif s.startswith("//"):
            doc_buf.append(s.lstrip("/").rstrip())
        elif s.startswith("&"):
            dir_buf.append(s)
        elif re.match(r"^Экспорт\s*$", s, re.IGNORECASE):
            pend_export = True
        elif s:
            doc_buf, dir_buf, pend_export = [], [], False
        i += 1
    return chunks


def iter_files(cf_root: Path, scope: str):
    """Файлы .bsl области: modules-exported/modules-all — общие модули;
    modules-object-form — формы/объекты/менеджеры."""
    if scope in ("modules-exported", "modules-all"):
        root = cf_root / "CommonModules"
        for d in sorted(root.iterdir()):
            if not d.is_dir():
                continue
            f = d / "Ext" / "Module.bsl"
            if not f.exists():
                f = d / "Module.bsl"
            if f.exists():
                yield f
    elif scope == "modules-object-form":
        skip = {"CommonModules", "CommonForms", "CommonTemplates",
                "ConfigurationDef"}
        for md in sorted(cf_root.iterdir()):
            if not md.is_dir() or md.name in skip:
                continue
            for f in sorted(md.rglob("*.bsl")):
                parts = set(f.parts)
                if "Forms" in parts or f.name in ("Module.bsl",
                                                  "ManagerModule.bsl",
                                                  "ObjectModule.bsl"):
                    yield f
