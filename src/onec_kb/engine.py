# -*- coding: utf-8 -*-
"""Ядро: эмбеддинги, таблицы LanceDB, BM25, гибридный поиск."""
import os

os.environ.setdefault("OMP_NUM_THREADS", str(min(8, os.cpu_count() or 4)))

MODEL = os.environ.get("KB_MODEL",
                       "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
_model = None


def get_model():
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        _model = TextEmbedding(MODEL)
    return _model


def decompound(s: str) -> str:
    import re
    low, up = "абвгдеёжзийклмнопрстуфхцчшщъыьэюяa-z", "А-ЯЁA-Z"
    s = re.sub(rf"(?<=[{low}])(?=[{up}])", " ", s)
    s = re.sub(rf"(?<=[{up}])(?=[{up}][{low}])", " ", s)
    return s


def chunk_text(c):
    parts = [f"[{c['context']}]"]
    if c.get("region"):
        parts.append(f"область: {c['region']}")
    if c.get("name") and c.get("kind") != "card":
        parts.append(decompound(c["name"]))
    if c.get("exported"):
        parts.append("экспортная")
    if c.get("directives"):
        parts.append(c["directives"])
    parts.append(c["signature"])
    if c.get("doc"):
        parts.append(c["doc"])
    parts.append(c.get("body", ""))
    return "\n".join(p for p in parts if p)


def embed_text(c):
    """Короткий текст для вектора: длинное тело/реквизиты размывают MiniLM."""
    if c.get("embed"):
        return c["embed"]
    parts = [f"[{c['context']}]", decompound(c.get("name", "")), c["signature"]]
    if c.get("region"):
        parts.append(c["region"])
    if c.get("doc"):
        parts.append(c["doc"])
    body = (c.get("body") or "").strip()[:300]
    if body:
        parts.append(body)
    return "\n".join(p for p in parts if p)


def rows_for(chunks, model=None):
    model = model or get_model()
    vecs = list(model.passage_embed([embed_text(c) for c in chunks],
                                    batch_size=64))
    rows = []
    for c, v in zip(chunks, vecs):
        rows.append({
            "id": c["id"], "object": c["object"], "mdtype": c["mdtype"],
            "module": c["module"], "module_path": c["module_path"],
            "name": c["name"], "kind": c["kind"],
            "exported": bool(c.get("exported")),
            "signature": c["signature"], "doc": c.get("doc", ""),
            "body": c.get("body", ""), "context": c["context"],
            "region": c.get("region", ""),
            "text": c["text"] if c.get("text") else chunk_text(c),
            "vector": list(map(float, v)),
        })
    return rows


FTS_CONFIG_KW = dict(analyzer="code", split_identifiers=True,
                     split_on_numerics=False, preserve_original=True,
                     lower_case=True, ascii_folding=False,
                     stem=True, language="Russian")


def ensure_table(db, name, rows):
    if name in db.table_names():
        db.open_table(name).add(rows)
    else:
        db.create_table(name, data=rows)


def ensure_fts(db, name):
    from lancedb.index import FTS
    t = db.open_table(name)
    t.create_index("text", config=FTS(**FTS_CONFIG_KW), replace=True)


def hybrid_rows(table, query, vec, k, where=None):
    cand = min(k * 3, 60)
    lists = []
    try:
        q = table.search(vec).metric("cosine").limit(cand)
        if where:
            q = q.where(where)
        lists.append(q.to_list())
    except Exception:
        pass
    try:
        q = table.search(query, query_type="fts").limit(cand)
        if where:
            q = q.where(where)
        lists.append(q.to_list())
    except Exception:
        pass
    if not lists:
        return []
    fused = {}
    for lst in lists:
        for rank, r in enumerate(lst):
            e = fused.setdefault(r["id"], [0.0, r])
            e[0] += 1.0 / (60 + rank + 1)
    out = [v[1] for _, v in sorted(fused.items(), key=lambda kv: -kv[1][0])[:k]]
    for r in out:
        for col in ("_distance", "_score"):
            try:
                del r[col]
            except Exception:
                pass
    return out


def fmt(r, body_chars=220):
    icon = "🗂" if r["kind"] == "card" else ("E" if r["exported"] else " ")
    out = [f"── {icon} {r['signature']}",
           f"   {r['context']}  |  {r['module_path']}"]
    if r.get("doc"):
        out.append("   📄 " + r["doc"].replace("\n", "\n   ")[:400])
    body = (r.get("body") or "").strip()
    if body:
        first = body if r["kind"] == "card" else " / ".join(
            l.strip() for l in body.splitlines()[:3])
        out.append("   " + first[:body_chars])
    return "\n".join(out)


def search(db_path, query, top=8, exported=False, include_objects=True,
           subsystem=None):
    import lancedb
    from . import subs as subs_mod
    keys = None
    if subsystem:
        name = subs_mod.resolve(db_path, subsystem)
        if name is None:
            raise ValueError(f"подсистема не найдена: {subsystem} "
                             "(список: 1c-kb subsystems)")
        keys = subs_mod.object_keys(db_path, name)
    fetch = max(top * 4, 40) if keys else top

    def _keep(rows):
        if keys is None:
            return rows[:top]
        return [r for r in rows
                if f"{r['mdtype']}.{r['object']}".lower() in keys][:top]

    db = lancedb.connect(str(db_path))
    vec = list(next(get_model().query_embed([query])))
    cards = methods = []
    if include_objects and "objects" in db.table_names():
        cards = _keep(hybrid_rows(db.open_table("objects"), query, vec,
                                  max(3, top // 2) if not keys else fetch))
    if "methods" in db.table_names():
        methods = _keep(hybrid_rows(db.open_table("methods"), query, vec,
                                    fetch if keys else top,
                                    "exported = true" if exported else None))
    return cards, methods


def card_by_name(db_path, name, mdtype=""):
    import lancedb
    t = lancedb.connect(str(db_path)).open_table("objects")
    where = f"object = '{name}'" + (f" and mdtype = '{mdtype}'" if mdtype else "")
    return t.search().where(where).limit(5).to_list()
