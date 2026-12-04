# SignalCheck

SignalCheck перевіряє український текст повідомлення на можливі ризикові ознаки, показує дослівні фрагменти-докази й обережні наступні кроки. Результат не доводить шахрайство; посилання не відкриваються, повідомлення не надсилається й текст не записується до журналу або бази даних.

Поточний каркас використовує підставного провайдера `mock`. Він повертає детермінований структурований результат від локального baseline і не потребує ключа або мережевого виклику. Провайдер Gemini поки є контрольованою заготовкою й не виконує запитів.

## Запуск у Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Відкрий `http://127.0.0.1:8000`. Можна скористатися прикладом або вставити текст і вибрати «Перевірити текст».

## API

- `GET /api/health` — liveness, конфігурація без секретів і стан сховища.
- `GET /api/ready` — готовність приймати запити.
- `POST /api/analyze` — синхронна перевірка тексту; відповідь має `X-Request-ID`.

Контракт і формати помилок описані в [`docs/api.md`](docs/api.md).

## Перевірки

```powershell
python -m pytest -q
python -m eval.run
```

Eval-набір містить 10 синтетичних прикладів типів normal, edge, negative та adversarial.

## Структура

- `app/main.py` — HTTP-контролер, health/readiness і формат помилок.
- `app/service.py`, `app/orchestration.py` — сценарій і перевірка структурованого результату.
- `app/gateway.py`, `app/providers/` — шлюз і замінні реалізації провайдера.
- `app/settings.py`, `app/models.py` — конфігурація та контракти даних.
- `app/storage.py`, `app/telemetry.py` — SQLite-метадані й журналювання без тексту повідомлення.
- `docs/architecture.md`, `docs/adr/` — схема та записи архітектурних рішень.

`docs/passport.md` містить паспорт проєкту, а `docs/backlog.md` — роботи наступних етапів.
