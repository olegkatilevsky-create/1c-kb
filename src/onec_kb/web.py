# -*- coding: utf-8 -*-
"""Web-UI «для аналитика без консоли»: одна страница + JSON API.

1c-kb web [--host 127.0.0.1] [--port 8765] [--base ИМЯ]
"""
import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from .config import load_registry, load_config, index_dir, dump_dir
from .engine import card_by_name, search

FIELDS = ("id", "object", "mdtype", "module", "module_path", "name", "kind",
          "exported", "signature", "doc", "body", "context", "region")


def _slim(rows):
    return [{k: r.get(k, "") for k in FIELDS} for r in rows]


def _bases():
    reg = load_registry()
    out = {}
    for name, info in reg.items():
        root = __import__("pathlib").Path(info["path"])
        cfg = load_config(root)
        out[name] = index_dir(root, cfg)
    return out


def create_app(default_base=None):
    app = FastAPI(title="1c-kb", docs_url=None, redoc_url=None)

    def pick(base):
        bases = _bases()
        if not bases:
            raise HTTPException(500, "реестр пуст: запусти 1c-kb init в проекте базы")
        if base and base in bases:
            return bases[base]
        if default_base and default_base in bases:
            return bases[default_base]
        if len(bases) == 1:
            return next(iter(bases.values()))
        raise HTTPException(400, f"укажи base: {sorted(bases)}")

    @app.get("/api/bases")
    def api_bases():
        import lancedb
        out = []
        for name, idir in _bases().items():
            tables = {}
            try:
                db = lancedb.connect(str(idir))
                for t in db.table_names():
                    tables[t] = db.open_table(t).count_rows()
            except Exception:
                pass
            out.append({"name": name, "tables": tables})
        return out

    @app.get("/api/search")
    def api_search(q: str, top: int = 8, exported: bool = False,
                   objects: bool = True, base: str = ""):
        if not q.strip():
            return {"cards": [], "methods": []}
        cards, methods = search(pick(base), q, top, exported, objects)
        return {"cards": _slim(cards), "methods": _slim(methods)}

    @app.get("/api/card")
    def api_card(name: str, mdtype: str = "", base: str = ""):
        rows = card_by_name(pick(base), name.replace("'", ""), mdtype)
        return {"rows": _slim(rows)}

    @app.get("/", response_class=HTMLResponse)
    def index():
        return INDEX_HTML

    return app


INDEX_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>База знаний 1С</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--text:#e6e9ef;--muted:#9aa4b2;--acc:#4f8cff;--line:#252a34}
@media(prefers-color-scheme:light){:root{--bg:#f6f7f9;--panel:#fff;--text:#1c2230;--muted:#5b6575;--acc:#2962ff;--line:#e3e7ee}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,sans-serif;background:var(--bg);color:var(--text)}
.wrap{max-width:900px;margin:0 auto;padding:24px 16px 60px;overflow-wrap:anywhere}
h1{font-size:20px;margin:6px 0 16px}.row{display:flex;gap:8px;flex-wrap:wrap}
input,select,button{font:inherit;color:var(--text);background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
input[type=search]{flex:1;min-width:220px;overflow:hidden}button{background:var(--acc);border:0;color:#fff;cursor:pointer;font-weight:600}
button.sec{background:var(--panel);color:var(--text);border:1px solid var(--line);font-weight:400}
label.opt{display:flex;align-items:center;gap:6px;color:var(--muted);font-size:13px;margin:10px 12px 0 0;cursor:pointer}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:26px 0 8px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin-bottom:10px;overflow-wrap:anywhere;hyphens:auto}
.sig{font-weight:650;line-break:loose}.path{color:var(--muted);font-size:12px;margin-top:2px;cursor:pointer;word-break:break-all}
.path:hover{color:var(--acc)}
.doc,.body{margin-top:8px;white-space:pre-wrap;font-size:13.5px}
.doc{color:var(--text)}.body{color:var(--muted);font-family:ui-monospace,Consolas,monospace;font-size:12.5px;max-height:8em;overflow:auto}
.chip{display:inline-block;font-size:11px;padding:1px 8px;border-radius:99px;background:var(--line);color:var(--muted);margin-left:8px;vertical-align:2px}
#st{color:var(--muted);font-size:13px;margin-top:12px}.err{color:#e5534b}
.toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:var(--acc);color:#fff;padding:8px 16px;border-radius:10px;opacity:0;transition:.3s}
</style></head><body><div class="wrap">
<h1>База знаний конфигурации 1С <span id="bchip" class="chip"></span></h1>
<div class="row">
 <input id="q" type="search" placeholder="Вопрос по конфигурации, имя объекта или функции…" autofocus>
 <select id="base" style="display:none"></select>
 <button id="go">Найти</button>
</div>
<div class="row"><label class="opt"><input id="exp" type="checkbox"> только экспортные функции</label>
<label class="opt"><input id="obj" type="checkbox" checked> искать по метаданным</label></div>
<div id="st"></div><div id="out"></div>
</div><div class="toast" id="toast">скопировано</div>
<script>
const $=id=>document.getElementById(id);
async function j(u){const r=await fetch(u);if(!r.ok)throw new Error((await r.json()).detail||r.status);return r}
function esc(s){return (s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function card(r){const k=r.kind==='card'?'🗂':(r.exported?'E':'•');
 return `<div class="card"><div class="sig">${k} ${esc(r.signature)}</div>
 <div class="path" onclick="cp('${esc(r.module_path)}')" title="клик — скопировать путь">${esc(r.context)} | ${esc(r.module_path)}</div>
 ${r.doc?`<div class="doc">${esc(r.doc).slice(0,500)}</div>`:''}
 ${r.body?`<div class="body">${esc(r.body).slice(0,700)}</div>`:''}</div>`}
async function cp(t){await navigator.clipboard.writeText(t);const el=$('toast');el.style.opacity=1;setTimeout(()=>el.style.opacity=0,900)}
async function go(){const q=$('q').value.trim();if(!q)return;
 $('st').textContent='ищу…';$('out').innerHTML='';
 const p=new URLSearchParams({q,top:8,exported:$('exp').checked,objects:$('obj').checked,base:$('base').value});
 try{const d=await (await j('/api/search?'+p)).json();
  let h='';if(d.cards.length)h+='<h2>Метаданные</h2>'+d.cards.map(card).join('');
  if(d.methods.length)h+='<h2>Код (общие модули)</h2>'+d.methods.map(card).join('');
  $('out').innerHTML=h||'<div class="err">ничего не найдено</div>';$('st').textContent=''}
 catch(e){$('st').innerHTML='<span class="err">'+esc(e.message)+'</span>'}}
async function initbases(){const b=await (await j('/api/bases')).json();
 if(b.length>1){const s=$('base');s.style.display='';for(const x of b)s.insertAdjacentHTML('beforeend',`<option>${x.name}</option>`)}
 else if(b.length==1){$('bchip').textContent=b[0].name;
  const t=b[0].tables;const n=[];if(t.methods)n.push(t.methods.toLocaleString('ru')+' методов');if(t.objects)n.push(t.objects.toLocaleString('ru')+' объектов');
  $('bchip').textContent=b[0].name+' · '+(n.join(' · ')||'индекс пуст')}}
$('go').onclick=go;$('q').addEventListener('keydown',e=>{if(e.key=='Enter')go()});
initbases();
</script></body></html>"""
