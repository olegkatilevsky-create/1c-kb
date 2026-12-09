# 1c-kb

Векторная база знаний по **выгрузке конфигурации 1С** (формат flat-v8 `src/cf`):
гибридный поиск (вектор + BM25) по метаданным и экспортным методам общих модулей.
CLI + MCP-сервер (Hermes, VS Code и любой другой MCP-клиент). 1С на машине **не нужна** —
только исходники выгрузки. Python 3.10+. Работает на Windows, Linux
(x86_64 и aarch64) и macOS — эмбеддинги считаются на CPU через onnxruntime.

## Установка

```bash
uv tool install git+https://github.com/olegkatilevsky-create/1c-kb.git      # или
pip install git+https://github.com/olegkatilevsky-create/1c-kb.git          # в venv
```

При первом построении индекса скачивается ONNX-модель
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (~240 МБ; кэш —
`~/.cache/fastembed`, в Windows `%TEMP%\fastembed_cache`).
Другая модель — переменная окружения `KB_MODEL` (поддерживаются
`sentence-transformers/paraphrase-multilingual-mpnet-base-v2`,
`intfloat/multilingual-e5-large`, `minishlab/potion-multilingual-128M`;
у них другая размерность векторов, готовый индекс придётся перестроить).

## Обновление

Сам пакет (установка шла из git, обновление — переустановкой той же команды):

```bash
uv tool upgrade 1c-kb                              # для uv tool
pip install --upgrade --force-reinstall --no-cache-dir \
    git+https://github.com/olegkatilevsky-create/1c-kb.git    # для pip
```

Индекс базы — отдельно от пакета, после правок в выгрузке:

```bash
1c-kb sync            # пересчитает только изменённые файлы
1c-kb status          # что устарело
```

`sync` идемпотентен и инкрементален (по sha256), поэтому его можно повесить на
cron/планировщик после каждого `dump config`. Смена модели (`KB_MODEL`) — это
другие векторы: готовый индекс с ней несовместим, нужно удалить директорию
индекса и заново `1c-kb init` (или `rm <индекс>/state.json` + `sync` при
совместимом формате).

## Быстрый старт (в проекте с выгрузкой)

```bash
cd C:/proj/МояКонфигурация        # внутри проекта должен быть src/cf (dump config)
1c-kb init                        # индекс: ./.1c-kb/, база попадает в реестр
1c-kb search "как рассчитывается себестоимость" --top 5
1c-kb card Номенклатура --mdtype Catalogs
1c-kb status                      # покрытие и устаревание
1c-kb sync                        # после правок кода: только изменённые файлы
```

Если выгрузки нет — выгрузите её через 1C Platform Tools (MCP `1c`, dump config),
затем `1c-kb init --dump src/cf`.

## Области индексации (scopes)

| scope | что | по умолчанию |
|---|---|---|
| `cards` | карточки метаданных (справочники, документы, регистры, отчёты…) | ✅ |
| `modules-exported` | экспортные методы общих модулей | ✅ |
| `modules-all` | все методы общих модулей (⚠ пересоздаёт таблицу methods) | ⬜ |
| `modules-object-form` | модули форм/объектов/менеджеров | ⬜ |

Добавить позже: `1c-kb sync --scope modules-all` (или `modules-object-form`).

## MCP-сервер

```bash
1c-kb serve        # stdio
```

Hermes (`config.yaml`):
```yaml
mcp_servers:
  1c-kb:
    command: 1c-kb        # или полный путь к Scripts/1c-kb.exe
    args: [serve]
```

VS Code (`.vscode/mcp.json` проекта):
```json
{ "servers": { "1c-kb": { "type": "stdio", "command": "1c-kb", "args": ["serve"] } } }
```

Инструменты: `kb_search(query, base, top, exported, include_objects)`,
`kb_object(name, mdtype, base)`, `kb_bases()`, `kb_status(base)`. `base` — имя
из `kb_bases`/`1c-kb list` (реестр `~/.1c-kb/projects.json`); указывать
обязательно, если баз несколько.

Сервер отдаёт клиентам поле `instructions` (порядок работы: kb_bases →
kb_search/kb_object, проверка свежести через kb_status, «тела обрезаны —
открывай файл по module_path»), так что поддерживающие его агенты (VS Code,
Cursor, Hermes) получают инструктаж автоматически, без отдельных скилов.

## Команды

```
1c-kb init [PATH] [--dump D] [--index DIR] [--name N] [--scope S ...] [--skip-build]
1c-kb sync [--base B] [--scope S ...] [--cards]
1c-kb search "запрос" [--top N] [--exported] [--no-objects] [--base B]
1c-kb card ИМЯ [--mdtype M] [--base B]
1c-kb status | list | serve
1c-kb web [--host H] [--port 8765] [--base B]   # веб-UI для аналитика без консоли
```

## Веб-интерфейс

`1c-kb web` запускает одностраничный поиск (FastAPI + инлайн HTML, без CDN —
работает офлайн). По умолчанию слушает `127.0.0.1:8765`; `--host 0.0.0.0` —
доступ из локальной сети (аутентификации нет — только за доверенным периметром
или через SSH/туннель). Аналитик вводит вопрос и видит секции «Метаданные» и
«Код (общие модули)»; клик по пути модуля копирует его в буфер обмена.
Модель эмбеддингов загружается один раз при запуске сервера.

## Платформы

Сам пакет кроссплатформенный (Windows / Linux x86_64 / Linux aarch64 / macOS):
чистый Python, под все бинарные зависимости есть wheel-пакеты для этих платформ
(проверено), пути — `pathlib`, файлы — UTF-8.

Выгрузка конфигурации (`dump config`) тоже не привязана к Windows: платформа 1С
выпускается для Windows, Linux и macOS, а 1C Platform Tools ищет её на всех
трёх (`/opt/1cv8`, `/opt/1C/v8.3`). Можно вести индекс на той же машине, а
можно гонять `src/cf` на отдельный сервер (rsync/git/шара) и запускать там
только `sync`, `search`, `serve` и `web` — например, `1c-kb web --host 0.0.0.0`
как сетевой поиск для аналитиков.

На Linux кэш модели — `~/.cache/fastembed`, реестр баз — `~/.1c-kb/projects.json`.
Индекс LanceDB переносим между ОС, но надёжнее собрать заново на месте (`init`).

## Как это работает

- Парсер `.bsl`: `Экспорт` в конце строки (стиль УТ/ERP), комментарии-доки `// Параметры:`,
  `#Область`, директивы, флаги общего модуля из XML.
- Карточки из XML: синонимы, реквизиты с типами (`cfg:CatalogRef.…`), ТЧ,
  измерения/ресурсы, значения перечислений.
- Индекс: LanceDB (вектор 384d + BM25 с `analyzer=code`, русским стеммером и
  распадкой идентификаторов `ПолучитьСчетаУчета → получить счета учет`).
- Вектор считается по КОРОТКОМУ тексту (имя + синонимы + док-комментарий), BM25 — по полному.
- Синхронизация по sha256 (`.1c-kb/state.json`), батчами, идемпотентно.

Ориентировочное время на CPU: карточки ~8,5 тыс. ≈ 8 мин; общие модули УТ
(~77 тыс. методов) ≈ 50 мин; один запрос ≈ 1–3 с.

## Roadmap

- Авторизация токеном для `web --host 0.0.0.0`.
- Кросс-энкодер-ребейкинг топ-N.
- Слой «кто вызывает / где переопределено» (граф вызовов из всех .bsl).
