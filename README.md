# AI-агент разбора чеков

AI-агент, который превращает чек (текст, фото/скан, электронный чек из email или
голосовое сообщение) в структурированную запись о покупке: магазин, дата/время,
список товаров с ценами, нормализованные названия, категории трат и проверка
суммы. Агент построен на **LangGraph**, использует **RAG** (Qdrant) для
переиспользования структур чеков и алиасов названий, и включает
**human-in-the-loop** (HITL) подтверждение результата.

---

## 1. Какую задачу решает агент

Пользователь присылает чек в одном из форматов:

- **текст** — например, «Пятёрочка, молоко 100, хлеб 50, итого 150»;
- **изображение/скан** — фото чека (PaddleOCR или vision-LLM — настраивается через `RECEIPT_IMAGE_ENGINE`);
- **голосовое сообщение** — транскрипция через локальный Whisper-бэкенд;
- **электронный чек из email** — как текст (адаптер-заглушка, см. ограничения).

Агент:

1. определяет, действительно ли это информация о покупке (отсекает не-чеки);
2. извлекает текст (OCR/транскрипция) при необходимости;
3. ищет в базе знаний уже известную структуру чека этого магазина (RAG);
4. извлекает позиции, суммы, дату/время с указанием строк-источников;
5. нормализует названия товаров и проставляет категории трат;
6. проверяет, что сумма позиций сходится с итогом чека;
7. показывает разбор пользователю на подтверждение (HITL) и, при наличии правок,
   точечно переигрывает нужные шаги;
8. сохраняет подтверждённую структуру и алиасы названий в Qdrant для будущего
   переиспользования.

---

## 2. Архитектура

Слоистая архитектура с разделением транспорта, оркестрации и доменной логики:

```
channels (CLI/UI, заглушки telegram/api/email)
        │  MessageEnvelope
        ▼
   InMemoryBroker  ◄────────────►  Dispatcher (маршрутизация ответов в канал)
        │
        ▼
   Orchestrator (цикл обработки, HITL, загрузка медиа, LangFuse)
        │  astream
        ▼
   LangGraph (граф узлов, чекпоинты в PostgreSQL)
        │
        ├── LLM (OpenRouter, профили fast/strong/receipt_extraction)
        ├── Tools (validate / search_pattern / save_pattern)
        ├── RAG: Qdrant + Ollama embeddings
        ├── OCR: PaddleOCR / vision-LLM
        ├── Whisper (локальная транскрипция, опционально)
        └── MinIO/S3 (хранение оригиналов медиа, опционально)
```

Ключевые модули:

- [src/main.py](src/main.py) — точка входа, запускает CLI-сервер, оркестратор и диспетчер.
- [src/core/services/orchestrator.py](src/core/services/orchestrator.py) — цикл обработки сообщений, HITL, наблюдаемость.
- [src/core/graph/builder.py](src/core/graph/builder.py) — сборка графа LangGraph.
- [src/core/graph/nodes/](src/core/graph/nodes/) — узлы графа.
- [src/core/llm/tools.py](src/core/llm/tools.py) — инструменты агента.
- [src/core/receipt_patterns.py](src/core/receipt_patterns.py), [src/core/product_name_aliases.py](src/core/product_name_aliases.py) — RAG-хранилища.
- [src/adapters/infrastructure/broker.py](src/adapters/infrastructure/broker.py) — шина `inbox`/`outbox` между адаптерами и оркестратором.
- [src/adapters/dispatcher/router.py](src/adapters/dispatcher/router.py) — маршрутизация ответов обратно в канал.
- [src/adapters/channels/](src/adapters/channels/) — входные адаптеры (CLI, Web, заглушки).
- [config/settings.py](config/settings.py) — конфигурация (через `.env`).

### Каналы (channels)

Агент **не привязан к одному транспорту**. Входные адаптеры (channels) переводят
сообщение пользователя в единый формат [`MessageEnvelope`](src/core/domain/models.py)
с [`SourceContext`](src/core/domain/models.py) (`channel`, `client_id`). Бизнес-слой
(Orchestrator + LangGraph) работает только с envelope и не знает, откуда пришло
сообщение — TCP-сокет, WebSocket или будущий Telegram.

```mermaid
flowchart LR
    subgraph inputs [Input adapters]
        CLI[CLI TCP]
        Web[Web WebSocket]
        Stubs[telegram / api / email stubs]
    end
    Broker[InMemoryBroker]
    Orch[Orchestrator]
    Graph[LangGraph]
    Disp[Dispatcher]
    CLIout[CLI client]
    Webout[Browser]

    CLI -->|publish_input| Broker
    Web -->|publish_input| Broker
    Broker -->|consume_input| Orch
    Orch --> Graph
    Orch -->|publish_output| Broker
    Broker -->|consume_output| Disp
    Disp -->|channel=cli| CLIout
    Disp -->|channel=web| Webout
```

| Компонент | Файл | Роль |
|---|---|---|
| `InMemoryBroker` | [broker.py](src/adapters/infrastructure/broker.py) | `inbox` (адаптеры → оркестратор), `outbox` (оркестратор → диспетчер) |
| Input-адаптеры | [cli/server.py](src/adapters/channels/cli/server.py), [web/gateway.py](src/adapters/channels/web/gateway.py) | Парсят протокол канала, кладут envelope в `inbox` |
| `Orchestrator` | [orchestrator.py](src/core/services/orchestrator.py) | Читает `inbox`, гоняет граф, пишет ответы в `outbox` |
| `Dispatcher` | [router.py](src/adapters/dispatcher/router.py) | Читает `outbox`, по `envelope.source.channel` возвращает ответ в нужный адаптер |

**Реализованные каналы:**

- `cli` — TCP-сокет + консольный/Tkinter-клиент ([src/main.py](src/main.py));
- `web` — WebSocket + REST ([web/app.py](src/adapters/channels/web/app.py)).

**Заглушки** (контракт заложен, адаптер не реализован): `telegram`, `api`, `email`
— [telegram/stub.py](src/adapters/channels/telegram/stub.py) и аналоги. Dispatcher
для неподключённых каналов логирует «канал не реализован».

Каждый клиент канала получает `client_id` и `thread_id`; ответы и resume HITL
маршрутизируются обратно по `SourceContext`, чтобы несколько клиентов могли
работать параллельно без смешения диалогов.

### Почему граф, а не линейный pipeline

Задача требует **ветвлений по контексту**, поэтому выбран нелинейный агент на
LangGraph. Точки ветвления (больше двух):

1. **по типу входа** — `text` / `image` / `audio` (узел `input`);
2. **по вероятности покупки** — продолжать разбор или завершить (узел `initial_analysis`);
3. **найден ли RAG-паттерн чека** — переиспользовать структуру или описывать её заново (узел `find_receipt_pattern`);
4. **результат HITL** — сохранить или разобрать правки пользователя (узел `confirm_receipt_pattern`);
5. **тип правки в HITL** — точечный «fan-out» в структуру / нормализацию / категории (узел `feedback_replay_router`).

### Схема графа

```mermaid
flowchart TD
    START([START]) --> input
    input -->|text| initial_analysis
    input -->|image| img_to_text
    input -->|audio| audio_to_text
    img_to_text --> initial_analysis
    audio_to_text --> initial_analysis

    initial_analysis -->|"probability >= 0.5"| find_receipt_pattern
    initial_analysis -->|"иначе"| END1([END])

    find_receipt_pattern -->|"паттерн найден"| extract_receipt_parts
    find_receipt_pattern -->|"паттерн не найден"| describe_receipt_structure
    describe_receipt_structure --> extract_receipt_parts

    extract_receipt_parts -->|"обычный путь"| normalize_product_names
    extract_receipt_parts -->|"переигрывание правок"| feedback_replay_router
    normalize_product_names -->|"обычный путь"| categorize_purchase_items
    normalize_product_names -->|"переигрывание правок"| feedback_replay_router
    categorize_purchase_items -->|"обычный путь"| confirm_receipt_pattern
    categorize_purchase_items -->|"переигрывание правок"| feedback_replay_router

    confirm_receipt_pattern -->|"подтверждено"| save_receipt_pattern
    confirm_receipt_pattern -->|"есть правки"| parse_hitl_feedback
    parse_hitl_feedback --> feedback_replay_router

    feedback_replay_router --> describe_receipt_structure
    feedback_replay_router --> normalize_product_names
    feedback_replay_router --> categorize_purchase_items
    feedback_replay_router --> confirm_receipt_pattern

    save_receipt_pattern --> END2([END])
```

---

## 3. RAG

RAG используется и обоснован задачей: чеки одного магазина имеют повторяющуюся
структуру, а названия товаров — повторяющиеся сокращения. Две коллекции в Qdrant
(эмбеддинги через локальный Ollama):

- **`receipt_patterns`** — подтверждённые структуры чеков. Перед разбором агент
  ищет похожую структуру (нормализованный «скелет» чека: маркеры строк,
  обезличенные суммы/даты). Найденный паттерн переиспользуется и пропускает шаг
  `describe_receipt_structure`, повышая стабильность и снижая стоимость.
- **`product_name_aliases`** — соответствия «сырое название → нормализованное».
  При нормализации сначала проверяется база алиасов, и только при отсутствии
  совпадения вызывается LLM.

Это классический retrieval-сценарий (поиск по векторному сходству с порогами
`receipt_pattern_match_threshold` и `product_name_alias_match_threshold`),
поэтому RAG здесь даёт реальную пользу, а не усложняет систему.

---

## 4. Инструменты (tools)

Минимум три реальных инструмента, как минимум один — с внешней системой.
Определены в [src/core/llm/tools.py](src/core/llm/tools.py), привязаны к модели
(`bind_tools`) и **фактически вызываются** узлами графа:

| Инструмент | Что делает | Внешняя система | Где вызывается |
|---|---|---|---|
| `validate_receipt_total_tool` | Проверяет, что сумма позиций сходится с итогом | нет (детерминированная логика) | `extract_receipt_parts` |
| `search_receipt_pattern_tool` | Векторный поиск похожей структуры чека | **Qdrant** (HTTP) | `find_receipt_pattern` |
| `save_receipt_pattern_tool` | Сохраняет подтверждённую структуру | **Qdrant** (HTTP) | `save_receipt_pattern` |

Корректность вызова инструментов проверяется в eval-кейсах
([evals/eval_tool_calls.py](evals/eval_tool_calls.py)).

---

## 5. Наблюдаемость (LangFuse)

Трейсинг через LangFuse подключается в
[src/core/observability.py](src/core/observability.py) и прокидывается в граф как
`callbacks` в [orchestrator.py](src/core/services/orchestrator.py). В трейсах
видны: точки ветвления, вызовы LLM по профилям, вызовы инструментов, латентность.
`thread_id` используется как `session_id` для группировки шагов диалога (включая
HITL-возобновления).

Включение:

```env
LANGFUSE_ENABLED=true
LANGFUSE_PUBLIC_KEY=pk-...
LANGFUSE_SECRET_KEY=sk-...
LANGFUSE_HOST=https://cloud.langfuse.com   # или self-hosted URL
```

Интеграция опциональна и не мешает работе агента, если LangFuse выключен или
недоступен. Помимо LangFuse, в DEBUG-режиме (`APP_DEBUG=true`) агент стримит
собственные структурированные события (`debug_event`) в канал — удобно для
пошаговой демонстрации.

---

## 6. Benchmark и метрики

Набор из 12 тестовых запросов с ожидаемым результатом:
[benchmark/dataset.jsonl](benchmark/dataset.jsonl). Запуск и подсчёт метрик:

```bash
python -m benchmark.run_benchmark --output benchmark/results.json
```

Скрипт прогоняет каждый кейс через реальный граф (HITL отключается, чтобы каждый
запуск доходил до конца), считает **success rate** и латентность **p50/p95**.

### Метрики

| Метрика | Как измеряется | Значение |
|---|---|---|
| **success rate** | `benchmark/run_benchmark.py` | заполняется после запуска (`results.json`) |
| **latency p95** | `benchmark/run_benchmark.py` | заполняется после запуска |
| **cost per run** | LangFuse (токены × тариф модели) | зависит от выбранной модели OpenRouter |

> Значения латентности и стоимости сильно зависят от выбранной модели в
> OpenRouter и доступности локальных сервисов (Qdrant/Ollama), поэтому в таблице
> указан способ их получения. Стоимость за запуск удобнее всего читать прямо в
> LangFuse: он суммирует токены по всем LLM-вызовам внутри одного `session_id`.

---

## 7. Eval-кейсы

Три типа проверок ([evals/](evals/)), запуск всех сразу:

```bash
python -m evals.run_evals
```

- **Программный ассерт** — [evals/eval_assertions.py](evals/eval_assertions.py):
  детерминированные проверки структуры разбора и проверки суммы (offline).
- **LLM-as-judge** — [evals/eval_llm_judge.py](evals/eval_llm_judge.py):
  судья-LLM оценивает корректность итогового ответа против ожидания (требует
  `OPENROUTER_API_KEY`, иначе пропускается).
- **Проверка корректности tool-вызова** — [evals/eval_tool_calls.py](evals/eval_tool_calls.py):
  записывает фактические вызовы инструментов и проверяет, что вызваны нужные
  инструменты с правильными аргументами.

Offline-кейсы детерминированы за счёт content-aware фейкового LLM
([evals/harness.py](evals/harness.py)) и не зависят от состояния Qdrant.

---

## 8. Запуск

### Зависимости

```bash
uv sync            # или: pip install -e .
uv sync --extra ocr  # PaddleOCR: нужен при RECEIPT_IMAGE_ENGINE=auto или paddleocr
```

### Инфраструктура (для полного сценария)

- **PostgreSQL** — чекпоинты LangGraph (обязателен для запуска сервера).
- **Qdrant** (`localhost:6333`) и **Ollama** (`localhost:11434`, модель эмбеддингов
  `nomic-embed-text`) — RAG. При недоступности агент работает, но без
  переиспользования паттернов.
- **MinIO** — хранение оригиналов медиа (опционально, `MINIO_ENABLED`).
- **Whisper-сервер** — локальная транскрипция аудио (опционально, см. §9).

Для полного стека одной командой см. [Запуск через Docker Compose](#запуск-через-docker-compose) ниже.
Альтернатива — поднять сервисы по отдельности (`docker run` для postgres, qdrant, ollama).

### Конфигурация

```bash
cp .env.example .env
# заполните OPENROUTER_API_KEY и при необходимости остальные переменные
```

### Запуск через Docker Compose

Полный стек в одном файле [docker-compose.yml](docker-compose.yml): PostgreSQL,
Qdrant, Ollama (с автоматическим `pull nomic-embed-text`), MinIO, Whisper и
приложение (FastAPI + собранный React UI).

```mermaid
flowchart LR
    Browser --> app
    app --> postgres
    app --> qdrant
    app --> ollama
    app --> minio
    app --> whisper
    app --> OpenRouter
```

**Быстрый старт:**

```bash
cp .env.example .env
# обязательно: OPENROUTER_API_KEY

docker compose up --build
# UI: http://localhost:8000
# health: http://localhost:8000/api/health
```

**Нюансы:**

1. **Секреты** — `OPENROUTER_API_KEY` и прочие ключи читаются из `.env`.
   URL внутренних сервисов (`postgres`, `qdrant`, `ollama`, `minio`, `whisper`)
   переопределяются в `environment:` compose и **перекрывают** `localhost` из
   `.env` — это нормально.
2. **Первый запуск** — сервис `ollama-init` скачивает модель `nomic-embed-text`
   (обычно 1–3 минуты); контейнер `app` стартует только после успешного pull.
3. **Миграции** — `alembic upgrade head` выполняется автоматически в
   [docker/entrypoint.sh](docker/entrypoint.sh); таблицы чекпоинтов LangGraph
   создаёт `AsyncPostgresSaver.setup()` при старте приложения.
4. **Сборка** — multi-stage [Dockerfile](Dockerfile): React собирается в
   `web/dist`, Python 3.13 + зависимости через `uv sync`.
5. **Whisper и MinIO** — в compose включены по умолчанию (`WHISPER_ENABLED=true`,
   `MINIO_ENABLED=true`); голосовые сообщения и хранение оригиналов медиа работают
   без дополнительной настройки.
6. **Порт** — наружу публикуется только **8000** (Web UI, REST API, WebSocket).

**Выбор движка для изображений в Docker:**

Переменная `RECEIPT_IMAGE_ENGINE` задаётся **до запуска** (в `.env` или в командной
строке). Build-arg `INSTALL_OCR` управляет включением PaddleOCR в образ.

| Переменная | Где | Назначение |
|---|---|---|
| `RECEIPT_IMAGE_ENGINE` | runtime (`.env` / compose) | `auto` / `paddleocr` / `vision` |
| `INSTALL_OCR` | build-arg compose | `true` — PaddleOCR в образе; `false` — slim-образ без Paddle/OpenCV |

```bash
# Рекомендуется на CPU-only машинах (см. предупреждение ниже)
INSTALL_OCR=false RECEIPT_IMAGE_ENGINE=vision docker compose up --build
```

Или в `.env`:

```env
RECEIPT_IMAGE_ENGINE=vision
INSTALL_OCR=false
```

> **Производительность PaddleOCR в Docker на CPU.** На хостах **без GPU** PaddleOCR
> внутри контейнера работает **очень медленно**: инференс только на CPU, тяжёлые
> зависимости OpenCV/PaddlePaddle, холодный старт моделей. Для таких машин
> рекомендуется `RECEIPT_IMAGE_ENGINE=vision` и `INSTALL_OCR=false` — фото сразу
> уходит в vision-модель OpenRouter (`OPENROUTER_VISION_MODEL`), образ собирается
> быстрее и занимает меньше места. Режим `paddleocr` имеет смысл при GPU или когда
> важна полностью локальная обработка изображений без отправки фото наружу.

**Полезные команды:**

```bash
docker compose down          # остановка
docker compose down -v       # остановка + удаление volumes (БД, Qdrant, Ollama, MinIO)
docker compose build app   # пересборка только приложения
docker compose logs -f app # логи бэкенда
```

**Ограничения Docker-режима:**

- CLI (`CLI_HOST`/`CLI_PORT`) не используется — только Web UI на порту 8000;
- LangFuse остаётся внешним (cloud), если не настроен в `.env`;
- при `INSTALL_OCR=true` первый OCR может дополнительно скачивать модели Paddle,
  если warmup при сборке образа не прошёл.

### Демонстрация

```bash
# 1) запустить агента (сервер)
python -m src.main

# 2) в отдельном терминале — консольный клиент
python -m src.adapters.channels.cli.client
#   текст:        Пятёрочка молоко 100 хлеб 50 итого 150
#   изображение:  /image C:\path\receipt.jpg комментарий
#   аудио:        /audio C:\path\voice.mp3 комментарий

# либо графический клиент (Tkinter)
python -m src.adapters.channels.cli.ui_client
```

### Примеры запросов

Агент понимает разговорную речь и неструктурированный текст; итоговую сумму можно
назвать явно — агент также проверит сходимость позиций с итогом.

#### Текст (CLI или чат Web UI)

```
В Пятёрочке купил сыр за 50 рублей и бутылку молока за 125 рублей. Итого 175.
```

- **CLI** — вставьте строку в консольный клиент после `python -m src.adapters.channels.cli.client`;
- **Web UI** — вставьте в поле чата.

Ожидаемый разбор: магазин «Пятёрочка», две позиции с ценами, проверка суммы 175 ₽.

#### Голос (аудио)

Пример того, что можно **продиктовать** в микрофон (Web UI) или записать в файл для CLI:

```
Сегодня забежал в магазин у дома. Купил бананы за 50 рублей, молоко за 130 рублей и шоколад Алёнка за 90 рублей.
```

| Канал | Как отправить |
|---|---|
| Web UI | кнопка микрофона в чате (`WHISPER_ENABLED=true` в Docker/local) |
| CLI | `/audio C:\path\voice.webm` (после записи голосового файла) |

Whisper транскрибирует аудио локально; дальше агент разбирает **текст транскрипта**
так же, как обычное текстовое сообщение.

#### Изображение

Прикрепите фото чека в Web UI или отправьте `/image C:\path\receipt.jpg` в CLI —
содержимое распознаётся через PaddleOCR или vision-модель (см. `RECEIPT_IMAGE_ENGINE`).

### Web-UI (FastAPI + React)

Помимо CLI есть полноценный веб-интерфейс: чат с текстом/фото/микрофоном,
realtime-таймлайн прохождения графа, HITL и история платёжных данных с
просмотром оригиналов и ручной правкой.

> **Web UI — демонстрационный и тестовый канал**, а не единственный способ общения
> с агентом. Это реализация канала `web` поверх того же broker/dispatcher, что и CLI
> (см. [§2 «Каналы»](#каналы-channels)). Для интеграций (бот, API, email) предусмотрены
> отдельные адаптеры в `src/adapters/channels/`; ядро агента от транспорта не зависит.

При запуске через **Docker Compose** поднимается именно **web-канал** (порт 8000);
CLI в контейнере не стартует — это выбор режима деплоя, а не ограничение архитектуры.
Фронтенд уже встроен в образ (`web/dist`) — отдельный `npm run dev` не нужен, UI
доступен на http://localhost:8000.

**1. Миграции БД (доменные таблицы чеков).** Помимо чекпоинтов LangGraph веб-UI
хранит разобранные чеки в PostgreSQL (SQLAlchemy + Alembic):

```bash
uv run alembic upgrade head
```

Таблицы: `receipts`, `receipt_items`, `media_objects`, `receipt_edits`
(модели — [src/adapters/infrastructure/orm/models.py](src/adapters/infrastructure/orm/models.py)).
URL для SQLAlchemy выводится из `DATABASE_URL` автоматически (драйвер
`postgresql+psycopg`).

**2. Запуск бэкенда** (поднимает orchestrator + dispatcher внутри FastAPI
lifespan, тот же broker, что и у CLI). Запускайте **из корня проекта**:

```bash
uv run python -m src.adapters.channels.web        # host/port из WEB_HOST/WEB_PORT
```

На Windows запускайте именно через этот лаунчер: async psycopg несовместим с
`ProactorEventLoop`, который форсит CLI `uvicorn`, поэтому лаунчер сам поднимает
сервер на `SelectorEventLoop`. На Linux/macOS подойдёт и
`uv run uvicorn src.adapters.channels.web.app:app`.

**3. Фронтенд (Vite + React + Tailwind).** В dev-режиме Vite проксирует `/api`
и `/ws` на бэкенд:

```bash
cd web
npm install
npm run dev        # http://localhost:5173 (dev)
# или сборка статики, которую FastAPI отдаст с того же порта 8000:
npm run build      # -> web/dist
```

**Что умеет UI** (3 колонки):

- **Слева — история.** Список обработанных чеков (`GET /api/receipts`) с
  индикатором сходимости суммы и пометкой ручных правок.
- **Центр — чат.** Текст, прикрепление изображения (выбор файла + drag-drop),
  запись с микрофона (`MediaRecorder` → base64 → ветка AUDIO) и загрузка
  HTML-чека (email). Индикатор обработки и пузыри сообщений.
- **Справа — таймлайн и контекст.** Вертикальный realtime-таймлайн по событиям
  `stage` (узлы графа подсвечиваются по мере прохождения). Ниже — оригинал
  выбранного чека: изображение + распознанный OCR-текст, аудиоплеер +
  транскрипт, либо HTML-чек в sandbox-iframe. Под ним — редактируемые поля:
  строка «Магазин», строка «Дата/время» и строка на каждую позицию с выпадающим
  списком категорий.

**HITL в UI.** Когда граф приостанавливается на подтверждении, приходит событие
`hitl` с разбором; пользователь отвечает «да» или описывает правку прямо в чате
(ответ уходит как resume-сообщение).

**Распознавание изображений.** Движок задаётся переменной `RECEIPT_IMAGE_ENGINE`
в `.env` **до запуска** (настройка — [config/settings.py](config/settings.py),
логика — [src/core/graph/nodes/img_to_text.py](src/core/graph/nodes/img_to_text.py)):

| `RECEIPT_IMAGE_ENGINE` | Поведение |
|---|---|
| `auto` (дефолт) | PaddleOCR → при ошибке vision LLM |
| `paddleocr` | Только локальный PaddleOCR, без VL |
| `vision` | Сразу `OPENROUTER_VISION_MODEL`, PaddleOCR не вызывается |

Для локальной разработки пакет PaddleOCR (`uv sync --extra ocr`) нужен при режимах
`auto` и `paddleocr`. Vision-модель **обязана** принимать изображения
(`OPENROUTER_VISION_MODEL`, по умолчанию `google/gemini-2.0-flash-exp:free`).
Модели вроде `poolside/laguna-m.1:free` **не принимают изображения** — для фото
чеков их использовать нельзя.

В Docker на CPU-only машинах предпочтительнее `RECEIPT_IMAGE_ENGINE=vision` — см.
[Запуск через Docker Compose](#запуск-через-docker-compose).

**Ручная правка и обучение Qdrant.** Правки сохраняются через
`PATCH /api/receipts/{id}` и `PATCH /api/receipts/{id}/items/{item_id}`: сумма
пересчитывается (`validate_receipt_total`), выставляется `edited_by_user=true`,
а изменения пишутся в `receipt_edits` (аудит). При исправлении **названия**
позиции бэкенд учит алиас в Qdrant
(`ProductNameAliasStore.save(raw_name → corrected_name)`) — будущие чеки с тем же
OCR-токеном нормализуются автоматически. Это даёт стабильный выигрыш (ключ по
нормализованному `alias_key`), тогда как «битый» OCR-текст самому паттерну
помогает слабо, поэтому основная ставка сделана на алиасы.

**Хранилище медиа.** `MEDIA_STORAGE_BACKEND=auto` (по умолчанию): MinIO, если
настроен, иначе оригиналы пишутся на локальный диск (`MEDIA_LOCAL_DIR`,
по умолчанию `data/media`), чтобы UI мог показать исходное изображение/аудио.

---

## 9. Локальная транскрипция аудио (self-hosted)

Голосовые сообщения транскрибируются **в своём контуре** — аудио не покидает
локальную сеть. Клиент ([src/core/audio_transcription.py](src/core/audio_transcription.py))
обращается к OpenAI-совместимому эндпоинту
`POST {WHISPER_BASE_URL}/v1/audio/transcriptions`, который поддерживают
популярные self-hosted серверы (`faster-whisper-server`, HTTP-сервер
`whisper.cpp`). Включается флагом `WHISPER_ENABLED=true`.

В **Docker Compose** сервис Whisper уже поднят: внутри сети приложение обращается
к `http://whisper:8000` (`WHISPER_ENABLED=true` задан в compose).

Пример развёртывания вручную (без compose):

```bash
docker run -d -p 9001:8000 fedirz/faster-whisper-server:latest-cpu
# .env: WHISPER_ENABLED=true, WHISPER_BASE_URL=http://127.0.0.1:9001, WHISPER_MODEL=base
```

Если бэкенд выключен, узел `audio_to_text` использует транскрипт из metadata
сообщения (поведение по умолчанию).

---

## 10. Security-checklist

| Пункт | Статус | Комментарий |
|---|---|---|
| Секреты не в репозитории | ✅ реализовано | `.env` в `.gitignore`, есть `.env.example`; ключи только через окружение |
| Утёкший API-ключ | ⚠️ требует действия | `.env` **не попал в git** (проверено `git log --all -- .env`), но ключ хранился в открытом виде в рабочей копии — рекомендуется **отозвать и перевыпустить** |
| Нет хардкода кредов | ✅ реализовано | Убран боевой `database_url` из дефолтов `settings.py` |
| Валидация входных типов | ✅ реализовано | `node_input` отклоняет неизвестный `content_type` |
| Валидация выходов LLM | ✅ реализовано | Pydantic-схемы + retry на каждый структурированный ответ |
| Ограничение размера медиа | ✅ реализовано | `cli_max_frame_bytes` (лимит кадра сокета) |
| HITL перед записью в БД | ✅ реализовано | Паттерн сохраняется только после подтверждения пользователем |
| Изоляция данных по сессии | ✅ реализовано | `thread_id` как ключ чекпоинта и сброс сессии |
| Транскрипция в своём контуре | ✅ реализовано | Локальный Whisper, аудио не уходит наружу |
| Хранилище медиа | ✅ применимо | MinIO/S3 за креденшелами, по умолчанию выключено |
| Input guardrails (prompt-injection, PII-фильтр) | ⛔ открыто | Базовая валидация есть, спец-фильтров нет (см. «Дальнейшие улучшения») |
| Output guardrails (allowlist доменов tool) | ⛔ открыто | Инструменты ходят только в заданные внутренние сервисы; явного allowlist в коде нет |
| Rate limiting / квоты | ⛔ открыто | Не реализовано |
| Аутентификация каналов | ⛔ открыто | CLI без аутентификации (локальная демонстрация) |

Легенда: ✅ реализовано · ⚠️ требует действия · ⛔ открыто · «применимо» — поддержано, но опционально.

---

## 11. Ограничения и заглушки

- Каналы ввода описаны в [§2 «Каналы»](#каналы-channels). Рабочие — **CLI/Tkinter**
  и **Web-UI**; **Telegram / API / Email** — заглушки
  ([telegram/stub.py](src/adapters/channels/telegram/stub.py),
  [api/stub.py](src/adapters/channels/api/stub.py),
  [email_imap/stub.py](src/adapters/channels/email_imap/stub.py)). Email-чек в
  Web-UI поддержан как загрузка HTML-файла (просмотр + извлечение текста);
  полноценный IMAP-канал — вне объёма.
- Локальная транскрипция аудио реализована, но **по умолчанию выключена** и
  требует поднятого Whisper-сервера.
- RAG-функции деградируют без Qdrant/Ollama (агент продолжает работать, но без
  переиспользования паттернов и алиасов).

---

## 12. Дальнейшие улучшения

- Guardrails в коде: input-фильтры (prompt-injection, PII), output-валидаторы,
  явный allowlist доменов для инструментов.
- Реализация Telegram-канала и публичного API с примерами `curl`.
- Деплой в облако с публичным URL.
- MCP-сервер для одного из инструментов.
- Метрики нагрузки и rate limiting.
