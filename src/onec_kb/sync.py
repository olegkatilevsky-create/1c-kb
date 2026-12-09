# -*- coding: utf-8 -*-
"""Построение и инкрементальная синхронизация индексов.

state: <index>/state.json = {"files": {"<scope>::<relpath>": sha256}}
Идемпотентно: перед add строки файла удаляются, state пишется после add.
"""
import hashlib
import json
import time
from pathlib import Path

from . import cards as cards_mod
from . import extract
from .config import index_dir
from .engine import ensure_fts, ensure_table, rows_for


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_state(idir: Path) -> dict:
    f = idir / "state.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"files": {}}


def save_state(idir: Path, state: dict):
    idir.mkdir(parents=True, exist_ok=True)
    (idir / "state.json").write_text(json.dumps(state, ensure_ascii=False),
                                     encoding="utf-8")


def build_cards(cf_root: Path, idir: Path, rebuild=False, progress=print):
    import lancedb
    chunk_list = list(cards_mod.iter_cards(cf_root))
    progress(f"карточек: {len(chunk_list)}")
    db = lancedb.connect(str(idir))
    if rebuild and "objects" in db.table_names():
        db.drop_table("objects")
    BATCH = 2000
    for i in range(0, len(chunk_list), BATCH):
        ensure_table(db, "objects", rows_for(chunk_list[i:i + BATCH]))
        progress(f"  {min(i + BATCH, len(chunk_list))}/{len(chunk_list)}")
    ensure_fts(db, "objects")
    from .subs import build_subsystems
    build_subsystems(cf_root, idir, progress=progress)
    return len(chunk_list)


def sync_modules(cf_root: Path, idir: Path, scope="modules-exported",
                 batch=100, progress=print):
    """Инкрементальная синхронизация .bsl области в таблицу methods."""
    import lancedb
    from .engine import get_model

    state = load_state(idir)
    files = list(extract.iter_files(cf_root, scope))
    t0 = time.time()
    changed, hashes = [], {}
    for f in files:
        rel = f.relative_to(cf_root).as_posix()
        key = f"{scope}::{rel}"
        h = _sha(f)
        hashes[key] = h
        if state["files"].get(key) != h:
            changed.append((key, rel, f))
    removed = [k for k in list(state["files"])
               if k.startswith(f"{scope}::") and k not in hashes]
    progress(f"{scope}: файлов {len(files)}, изменились {len(changed)}, удалены {len(removed)}")

    db = lancedb.connect(str(idir))
    if not changed and not removed:
        return 0

    if "methods" in db.table_names():
        tbl = db.open_table("methods")
        for k in removed:
            tbl.delete(f"module_path = '{k.split('::', 1)[1]}'")
            state["files"].pop(k, None)
    if changed:
        model = get_model()
        added = 0
        for i in range(0, len(changed), batch):
            part = changed[i:i + batch]
            chunks, rels = [], []
            for key, rel, f in part:
                try:
                    ch = extract.parse_module(f, cf_root)
                except Exception as e:
                    progress(f"  !! {rel}: {e}")
                    continue
                if scope == "modules-exported":
                    ch = [c for c in ch if c["exported"]]
                chunks.extend(ch)
                rels.append((key, rel))
            if "methods" not in db.table_names() and chunks:
                ensure_table(db, "methods", rows_for(chunks, model))
            else:
                if "methods" in db.table_names():
                    tbl = db.open_table("methods")
                    for _, rel in rels:
                        tbl.delete(f"module_path = '{rel}'")
                if chunks:
                    db.open_table("methods").add(rows_for(chunks, model))
            added += len(chunks)
            for key, _ in rels:
                state["files"][key] = hashes[key]
            save_state(idir, state)
            progress(f"  [{i + len(part)}/{len(changed)}] +{added} чанков, {time.time() - t0:.0f}с")
        ensure_fts(db, "methods")
        return added
    ensure_fts(db, "methods") if "methods" in db.table_names() else None
    save_state(idir, state)
    return 0


def stale_count(cf_root: Path, idir: Path):
    """Сколько файлов в state изменились/исчезли с момента последней синхронизации."""
    state = load_state(idir)
    stale = missing = 0
    for key, h in state["files"].items():
        if key.startswith("cards::"):
            continue
        rel = key.split("::", 1)[1]
        f = cf_root / rel
        if not f.exists():
            missing += 1
        elif _sha(f) != h:
            stale += 1
    return stale, missing
