# 1c-kb — описание проекта для продолжения разработки

Гибридная (вектор + BM25) база знаний по **выгрузке конфигурации 1С** (flat-v8
`src/cf` проекта 1C Platform Tools или плоская выгрузка конфигуратора —
`Configuration.xml` в корне папки, init пишет `dump: "."`; при конфликте
приоритет у `src/cf`) без установленной платформы: CLI `1c-kb`, MCP-сервер
(`1c-kb serve`) и web-UI для аналитика (`1c-kb web`). Python ≥3.10, пакет
`onec_kb`, лицензия MIT.

Вершина: **v0.7.0** (deadapi + исправлен флаг `Экспорт` в графе; ранее — v0.6.0 blast radius `1c-kb impact` / `kb_impact`). GitHub `olegkatilevsky-create/1c-kb` (origin, публичный),
зеркало GitVerse `edwit/1c-kb` (remote `gitverse`, пуш требует токен
GitLab — спросить у пользователя). Рабочая копия:
`C:/Users/jobst/Projects/1c-kb`, venv `.venv` (CLI:
`.venv/Scripts/1c-kb.exe`). Демо-база: `C:/Users/jobst/TestUT`
(выгрузка `src/cf`, индекс `tools/kb/db.lancedb`, свежесть — по `1c-kb status`).

## Архитектура (src/onec_kb/)

| модуль | роль |
|---|---|
| `cli.py` | команда `main()`, таблица `{cmd: fn}`; все флаги здесь |
| `config.py` | реестр баз `~/.1c-kb/projects.json`, `dump_dir()/index_dir()`, `DEFAULT_SCOPES = [cards, modules-exported, calls]`, опц. `modules-all`, `modules-object-form` |
| `extract.py` | разбор `.bsl`: методы, регионы, `decompound()` сложных слов |
| `cards.py` | XML метаданных → карточки объектов (рекурсивный поиск `<Properties>`) |
| `subs.py` | подсистемы: XML `Subsystems/**.xml` (+вложенные `…/Subsystems/X.xml`), иерархия развёрнута в родителя |
| `calls.py` | граф вызовов: определения/рёбра из всех `.bsl` (qualified, local, dynamic `ПолучитьОбщийМодуль/Вычислить`, `&Вместо`), многострочные заголовки — `RE_DEF`+`_exported()`; blast radius — обратный BFS `q_impact` (расстояние, группировка по объектам, обрезка 20k + флаг) |
| `sync.py` | инкрементальность: `state.json` = sha256 по ключу `<scope>::<relpath>`; карточки пересобираются только с `--cards` или при отсутствии таблицы |
| `engine.py` | гибрид: вектор (fastembed) + BM25 (lancedb FTS), RRF, секции cards/methods, фильтр `subsystem=` (пост-фильтр с over-fetch ×4) |
| `mcp_server.py` | MCP stdio; `instructions` в initialize; tools: kb_search, kb_object, kb_bases, kb_status, kb_callers, kb_overrides, kb_subsystems, kb_impact, kb_deadapi |
| `update.py` | selfupdate: версия из importlib.metadata, последняя = PyPI→release→тег→`main` pyproject (fallback-цепочка, таймаут 2.5 c); кэш `~/.1c-kb/update.json` (`last_check` пишется и при offline — офлайн не долбит сеть); `maybe_notify()` в конце `status`/`search`, stderr, раз в `1C_KB_UPDATE_CHECK_DAYS` (7), выкл. `1C_KB_NO_UPDATE_CHECK=1`; any exception → молча |
| `web.py` | FastAPI + инлайн HTML (без CDN); `/api/search|card|bases|callers|snippet`, кнопки «кто вызывает»/«контекст»+`vscode://` |

## Индекс `<project>/tools/kb/db.lancedb/`

- lancedb `methods` (экспортные методы общих модулей) и `objects` (карточки) —
  схемы в `sync.rows_for`; FTS: `FTS(analyzer="code", split_identifiers=True,
  preserve_original=True, lower_case=True, stem=True, language="Russian",
  ascii_folding=False)` — без этого русский не ищется;
- эмбеддинги: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`
  (fastembed, CPU; кэш ~240 МБ в `%TEMP%\fastembed_cache`); векторному тексту
  служит компактный `embed_text`, BM25 — полному;
- `state.json` — хэши синхронизации (ключи `calls::…` для графа);
- `calls.db` (sqlite): `defs(module,mlabel,name,name_lc,file,line,exported)`,
  `edges(caller_module,cmlabel,caller_method,callee_module,callee_method,
  callee_name_lc,file,line,kind)`;
- `subs.db` (sqlite): `subs(name,synonym,obj,obj_lc,mdtype)`, `subs_names`.
  TestUT: methods 76 983 / objects 8 585 / defs 625 724 / edges 2 249 919 (включая
  модули общих форм/макетов; пересобрано `sync --graph`) / подсистем 738 /
  экспортных методов общих модулей 81 005, из них deadapi 60.

## Ключевые грабли (проверено)

- SQLite `lower()/NOCASE` — только ASCII; кириллицу нормализовать в Python
  (колонки `*_lc` пишутся уже lower()).
- XML flat-v8 весь в namespace → `ET.find(".//{*}Name")`, не `"Name"`.
- `Экспорт` бывает ДО `Функция` и ПОСЛЕ закрывающей `)` заголовка; заголовки
  многострочные (~3.5 тыс.) — `_exported()` балансирует скобки до конца заголовка
  (обрезка до первой `)` теряла хвостовой `Экспорт`: defs были 158/615k вместо
  ~80k). После правок парсера — `1c-kb sync --scope calls --graph`.
- `mcp` 2.x: `from mcp.server.mcpserver import MCPServer`, fallback FastMCP.
- Полный текст в эмбеддинге размывает косинус — только компактный embed_text.
- Windows/git-bash: `taskkill //PID` не работает → PowerShell
  `Stop-Process -Id PID -Force`; коммиты `git -c user.name=jobst
  -c user.email=jobst@local`; токены — временным файлом в scratch и удалять.
- Прямая правка `~AppData/Local/hermes/config.yaml` запрещена →
  `hermes config set` (MCP `1c-kb` зарегистрирован на `.venv/Scripts/1c-kb.exe serve`).
- Полные имена md-типов в Content подсистем русские (`Справочник.X`) —
  маппинг `RU2MD` в `subs.py`.

## Быстрая проверка после изменений

```bash
cd C:/Users/jobst/TestUT
.venv/... 1c-kb status                       # свежо, счётчики
1c-kb search "получить ставку НДС номенклатуры" --top 3
1c-kb callers ПодставитьПараметрыВСтроку --limit 3   # 43 определения
1c-kb impact ПодставитьПараметрыВСтроку --depth 1 --limit 3   # blast radius (горячее имя: д1≈16,8 тыс.)
1c-kb deadapi --limit 5                        # мёртвый API (после --graph!)
1c-kb subsystems "Цены и скидки" --limit 5
1c-kb search "записать ценку" --subsystem "Цены и скидки"
1c-kb serve < handshake: tools из списка выше
1c-kb web --port 8765   # + GET /api/snippet?path=…&name=…
```

## Roadmap (детали в README.md)

Расширения `.cfe` с Support-статусами · авто-перестроение индекса при смене
модели · auth для web · cross-encoder rerank ·
`kb_dataflow` (регистры читает/пишет) ·
`diff` двух выгрузок · дубликаты (MinHash) · cron dump→sync · клик-фидбек RRF.

## Стиль

CLI/MCP/web-тексты и комментарии — по-русски; коду — simple stdlib+pydantic-free;
новые сущности — отдельный sqlite/lancedb файл в каталоге индекса + скоуп в
config (см. calls/subs как образец); всегда инкрементально через state.json.
