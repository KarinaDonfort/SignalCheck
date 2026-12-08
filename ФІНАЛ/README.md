# SignalCheck

SignalCheck перевіряє українське SMS чи повідомлення з онлайн-мийданчика
на можливі ризикові ознаки. Застосунок показує точні фрагменти-твердження,
рівень ризику й обережні наступні кроки; він не відкриває посилання і не
стверджує шахрайство як доведений факт.

Демо-перевірка може працювати повністю локально в `mock`-режимі без API-ключа.
У реальному режимі текст передається налаштованому провайдеру Gemini або
OpenAI-сумісному API.

## Розгорнута версія

Адресу розгорнутого застосунку додайте сюди після створення Render-сервісу:

`https://<ваш-сервіс>.onrender.com`

Доступ до маршрутів аналізу в production-поточному режимі захищений
`DEMO_TOKEN`. Для smoke-перевірки передайте токен змінною середовища:

```powershell
$env:DEMO_TOKEN="<демо-код>"
python scripts/smoke.py "https://<ваш-сервіс>.onrender.com" --demo-token $env:DEMO_TOKEN
```

## Швидкий запуск без ключа

### Windows PowerShell

```powershell
cd "C:\Users\karin\rzshi\ЕТАП 1\ФІНАЛ"
Copy-Item .env.example .env
(Get-Content .env) -replace '^LLM_PROVIDER=.*$', 'LLM_PROVIDER=mock' |
  Set-Content .env
(Get-Content .env) -replace '^LLM_API_KEY=.*$', 'LLM_API_KEY=' |
  Set-Content .env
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
sed -i 's/^LLM_PROVIDER=.*/LLM_PROVIDER=mock/' .env
sed -i 's/^LLM_API_KEY=.*/LLM_API_KEY=/' .env
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.init_data
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Після запуску відкрийте `http://127.0.0.1:8000`.

Перевірка очікуваного стану:

```text
GET /api/health -> 200 OK
GET /api/ready -> 200 OK
Підозріле SMS -> локальний mock-аналіз
```

## Запуск із справжнім Gemini

У локальному `.env`:

```text
LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.8-flash
LLM_API_KEY=<окремий некомітний ключ>
AI_ENABLED=1
APP_ENV=development
DEMO_TOKEN=
```

Ключ має бути окремим для розгортання. Не додавай реальний ключ у README,
`.env.example`, screenshots чи Git.

Запуск тією самою командою:

```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
```

## Змінні середовища

| Змінна | Призначення | Приклад |
|---|---|---|
| `APP_ENV` | development/test/production | `development` |
| `HOST` | адреса прослуховування | `127.0.0.1` або `0.0.0.0` |
| `PORT` | порт сервера | `8000` |
| `LLM_PROVIDER` | mock, recorded, gemini або openai | `mock` |
| `LLM_MODEL` | модель провайдера | `gemini-3.8-flash` |
| `LLM_API_KEY` | секрет реального провайдера | порожньо в mock |
| `LLM_BASE_URL` | OpenAI-сумісний endpoint | Google endpoint |
| `CORS_ORIGINS` | дозволені frontend-адреси через кому | конкретні URL |
| `DEMO_TOKEN` | секретний код доступу до AI/job routes | довгий випадковий рядок |
| `AI_ENABLED` | вмикає реальний виклик моделі | `1` |
| `BUDGET_DAILY_USD` | денний ліміт оцінки витрат | `1` |
| `BUDGET_MAX_CALLS` | денний ліміт викликів | `100` |
| `DATA_DIR` | папка даних і SQLite | `state` або `/data` |
| `DB_PATH` | шлях до метаданих SQLite | `state/signalcheck.sqlite3` |
| `LOG_FILE` | порожньо для stdout у production | порожньо |
| `LOG_LEVEL` | рівень журналу | `INFO` |
| `DOCS_ENABLED` | увімкнення `/docs` і OpenAPI | `1` development, `0` production |
| `APP_VERSION` | версія або commit | `dev` |

Повний приклад і пояснення — у [`.env.example`](.env.example).

## Команди проєкту

```powershell
python -m app.init_data
python -m pytest -q
python -m eval.run --target mock --cases eval/cases.json --k 3 --no-judge
python scripts/smoke.py "http://127.0.0.1:8000"
python -m pip_audit -r requirements.txt
```

Live-набір запускається лише явно:

```powershell
$env:LIVE_TESTS="1"
python -m eval.run --target openai-compatible --cases eval/cases.json --k 1 --no-judge
Remove-Item Env:LIVE_TESTS
```

Не запускайте live-набір разом із production-квитком у public-версії.

## Docker

Docker потрібен для відтворюваного образу та системного запуску.

```powershell
docker build -t signalcheck .
docker run --env-file .env -p 8000:8000 signalcheck
```

Образ працює від UID 10001, секрети не копіюються через `.dockerignore`,
залежності встановлюються перед кодом.

## Розгортання

Повна інструкція: [`docs/deployment.md`](docs/deployment.md).

Платформа у прикладі — Render Hobby/free compute: до 512 MB RAM,
без persistent disk у безкоштовному варіанті, можливе засинання екземпляра.
На production використовуються окремий ключ Gemini, Demo Token, денний бюджет,
rate limit і provider limit.

Після deploy перевірте:

```powershell
python scripts/smoke.py "https://<адреса>" --demo-token "<код>"
```

Після перезапуску jobs/result у пам'яті губляться свідомо. SQLite метадані
зберігати на persistent disk або зовнішній БД. Денний бюджет у пам'яті
обнуляється разом із процесом; реальна страховка — ліміт провайдера.

## Відкат

```bash
git tag -a v1.0 -m "версія для захисту"
git push origin v1.0
git revert <проблемний-commit>
git push origin main
```

У платформі виберіть попередній commit або позначений тег.

## Документація

- [Архітектура](docs/architecture.md)
- [Розгортання](docs/deployment.md)
- [План оцінювання](docs/evaluation.md)
- [API та помилки](docs/api.md)
- [Відомі обмеження](docs/reliability.md)
- [Паспорт](docs/passport.md)
- [Backlog](docs/backlog.md)
- [AI_USAGE](AI_USAGE.md)
