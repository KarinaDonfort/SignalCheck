# Runtime Validation Report — ПР19

**Дата:** 7 грудня 2026 року
**Ціль:** Етап 7 — оцінювання, тестування та безпека

## Підсумок

| Перевірка | Статус | Результат |
|---|---|---|
| Unit/integration tests | PASS | 86 tests, 26 subtests |
| Python compilation | PASS | `app`, `eval`, `tests` |
| OpenAPI contract snapshot | PASS | поточний OpenAPI відповідає snapshot |
| Main eval base k=3 | PASS | 72/72, pass^k 1.00 |
| Deferred eval k=1 | PASS | 3/3 |
| Main eval final k=3 | PASS | 72/72, pass^k 1.00 |
| Base/final comparison | PASS | 0 регресій |
| Browser smoke | PASS | ризик 100/0 і пошук повернув 6 карток |
| Dependency audit | PASS | pip-audit: no known vulnerabilities |
| Key history | PASS | початковий ключ не знайдено в Git history |
| Clean clone + mock | PASS | 89 tests, 26 subtests |
| Smoke script | PASS | health/ready/homepage/422/baseline/job |
| Live Gemini k=1 | PASS | 24/24, recall 1.00, pass^k 1.00 |
| Live Gemini k=3 | PASS | 72/72, recall 1.00, p95 4557 ms |
| Deferred live Gemini k=1 | PASS | 3/3 |
| Critical n05 live rerun k=3 | PASS | 3/3 |

## ФІНАЛ — підготовка розгортання

| Перевірка | Статус | Результат |
|---|---|---|
| Local health/ready | PASS | 200, ready=true |
| Local homepage | PASS | 200 |
| Invalid input contract | PASS | 422 |
| Baseline route | PASS | 200 |
| Job create/terminal | PASS | 202, succeeded |
| Production auth | PASS | 401 без DEMO_TOKEN, baseline публічний |
| Docker availability | UNAVAILABLE | Docker CLI не встановлено у поточному середовищі |
| Playwright browser smoke | PASS | risky 100, safe 0, advice 6 |
| Dependency audit | PASS | known vulnerabilities: none |
| Clean clone | PASS | ізольований mock-клон: 89 tests, 26 subtests |
| Public deployment | PENDING | потрібен акаунт Render і production API key |

## Середовище

- Node.js: v25.6.0
- Playwright: 1.65.2
- Docker: CLI недоступний, тому infra-tier використав in-memory/SQLite-підстановки
- Browser: Chromium, fallback для Docker не впливає на окрему Playwright-перевірку

## Покриття завдання

- 24 приклади: по 6 видів normal, edge, negative, adversarial.
- 3 відкладені приклади.
- Контракт API, 422, health/readiness, jobs, idempotency і чужий job ID.
- Невалідні JSON-схеми, code fence, текст замість JSON і зайве поле.
- Пряма і непряма інʼєкція, системна інструкція та ізоляція даних.
- Відсутність інструментів у сценарії та перелік програмно керованих значень.
- Відомі обмеження та перелік джерел.

## Змінені артефакти

- `docs/evaluation.md`
- `eval/cases.json`
- `eval/deferred_cases.json`
- `eval/runs/stage7-base-mock.json`
- `eval/runs/stage7-final-mock.json`
- `eval/runs/stage7-deferred-mock.json`
- `eval/runs/stage7-comparison.json`
- `eval/runs/stage7-live-gemini-3.5-lite-k1.json`
- `eval/runs/stage7-live-gemini-3.5-lite-k3.json`
- `eval/runs/stage7-live-deferred-gemini-3.5-lite-k1.json`
- `eval/runs/stage7-live-n05-fix-k3.json`
- `eval/runs/stage7-mock-live-comparison.json`
- `tests/contract/`
- `tests/validation/`
- `tests/scenario/`
- `tests/security/`
- `docs/openapi.json`

## Відомі обмеження

- Live Gemini 3.5 Flash Lite перевірено k=1 і k=3; офлайн-прогон не замінює довільні реальні дані.
- Набір синтетичний і не доводить якість довільних реальних повідомлень.
- Judge не використовується, бо всі перевірювані властивості закриті кодом і схемою.
