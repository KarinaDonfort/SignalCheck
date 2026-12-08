# Розгортання SignalCheck

## Вибір середовища

Для навчального прототипу обрано **Render Web Service**: платформа збирає Python
з репозиторію, дає HTTPS, змінні середовища й журнал; код не потребує власного
сервера. Це підходить для FastAPI + локального baseline + одноразового demo коду,
але локальна модель FastEmbed завантажує корпус у пам'ять і перший advice-пошук
може чекати мережу.

Альтернативи:

- **Hugging Face Spaces** — потрібні Docker/Gradio і обмеження конкретного рантайму.
- **VPS** — повний контроль і постійний диск, але потрібні Ubuntu update, reverse proxy,
  TLS, оновлення і backup.
- **Streamlit Community Cloud** — простіший запуск, але поточний інтерфейс FastAPI
  потребує переписування.

Рішення від **7 грудня 2026 року**: Render Hobby/free compute:
512 MB RAM, $0 за compute на free plan, диски платні $0.25/GB на місяць,
без persistent disk за замовчуванням. Тарифи перевіряються перед розгортанням:
<https://render.com/pricing>. Free-сервіс може засипати після простою; перший
запит очікує холодний старт, а файловий диск тимчасовий.

## Складові й стан

| Складова | Ресурс | Після перезапуску |
|---|---|---|
| Uvicorn/FastAPI процес | 1 process, до 512 MB | перевіряється startup; втрачається process memory |
| SQLite метадані | DATA_DIR DB_PATH | на persistent disk має зберігатися; demo може жити на /tmp і губитися |
| Job/result у memory | до 20 jobs, 30 min TTL | губляться; користувач отримує нове завдання |
| Budget/breaker/rate-limit cache | memory | обнуляються; реальна межа провайдера резервна |
| Advice index/corpus | репозиторій + embedding model cache | корпус відтворюється; ваги можуть завантажитися повторно |
| Журнал | stdout | Render збирає й зберігає за політикою платформ |

Тимчасова DATA_DIR=/tmp у render.yaml підходить для демонстрації. Для справжньої
persistent PostgreSQL/SQLite на persistent disk додати платну дискову пам'ять або
зовнішню БД і змінити `DB_PATH`.

## Робоча конфігурація

Обов'язкові production-змінні:

| Змінна | Приклад | Секрет |
|---|---|---|
| `APP_ENV` | `production` | ні |
| `LLM_PROVIDER` | `gemini` або `mock` | ні |
| `LLM_MODEL` | `gemini-3.8-flash` | ні |
| `LLM_API_KEY` | окремий ключ | так |
| `DEMO_TOKEN` | випадковий довгий рядок | так |
| `CORS_ORIGINS` | `https://signalcheck.onrender.com` | ні |
| `PORT` | задає Render | ні |
| `DATA_DIR` | `/tmp` або `/data` | ні |
| `DB_PATH` | `/tmp/signalcheck.sqlite3` або `/data/signalcheck.sqlite3` | ні |
| `LOG_FILE` | порожньо для stdout | ні |
| `AI_ENABLED` | `1` | ні |
| `BUDGET_DAILY_USD` | low demo value | ні |
| `BUDGET_MAX_CALLS` | low demo value | ні |
| `APP_VERSION` або Render commit var | SHA коміту | ні |

Settings перевіряє production startup: для real provider потрібен API key,
для production обов'язкові `DEMO_TOKEN` і конкретні `CORS_ORIGINS`.
Без них процес не стартує.

Маршрути з витратами захищені `X-Demo-Token` або `Authorization: Bearer`.
Токен приймається лише в заголовку — передавання через query string заборонене,
щоб він не потрапляв до URL-журналів чи історії браузера. Інтерфейс опитує
стан завдання раз на секунду із заголовком `X-Demo-Token`.
`/`, `/api/health`, `/api/ready`, `/api/ui-config` і `/api/analyze/baseline`
лишаються публічними.

## Запуск локально

### Windows PowerShell

```powershell
cd "C:\Users\karin\rzshi\ЕТАП 1\ФІНАЛ"
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m app.init_data
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

### Linux/macOS

```bash
cd "ФІНАЛ"
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.init_data
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Для запуску без ключа установіть у `.env`:

```text
LLM_PROVIDER=mock
LLM_API_KEY=
AI_ENABLED=1
APP_ENV=development
DEMO_TOKEN=
```

Для реального Gemini змініть тільки provider/model/key; приклад:

```text
LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.8-flash
LLM_API_KEY=<новий відкличений ключ>
APP_ENV=production
DEMO_TOKEN=<довгий випадковий код>
CORS_ORIGINS=https://your-host.example
```

Не додавайте ключ у Git або Docker build.

## Docker

```powershell
docker build -t signalcheck .
docker run --env-file .env -p 8000:8000 signalcheck
```

Dockerfile запускається від UID 10001, копіює requirements перед кодом,
ініціалізує дані окремим кроком і приховує `.env` через `.dockerignore`.

## Розгортання Render

1. Створити Web Service з репозиторію.
2. Runtime: Python або Docker.
3. Build command:

```text
pip install -r requirements.txt && python -m app.init_data
```

4. Start command:

```text
uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log
```

5. Додати секрети і змінні з таблиці вище.
6. Перевірити `GET /api/health` і `/api/ready`.

Поточний браузерний інтерфейс використовує опитування
`/api/jobs/{job_id}` раз на секунду; endpoint SSE лишається доступним
авторизованим клієнтам із підтримкою заголовків.

## Димова перевірка

```powershell
python scripts/smoke.py "https://<адреса>"
python scripts/smoke.py "https://<адреса>" --demo-token "<код>"
```

Скрипт перевіряє health, ready, homepage, 422, baseline і створення job.
Exit code 0 означає PASS.

Поточна перевірка:

- локальний mock-smoke: усі 7 перевірок пройшли;
- чистий mock-клон: venv установлено, init виконано, 89 тестів і
  26 subtests пройшли;
- Docker daemon у поточній машині недоступний, тому Docker-image build
  не заявляється як виконаний.

## Відкат

```bash
git tag -a v1.0 -m "версія для захисту"
git push origin v1.0
git revert <problematic-commit>
git push origin main
```

На Render вибрати попередній commit/manual deploy або позначений тег.
