# Runtime Validation Report — ПР19

**Дата:** 7 грудня 2026 року
**Ціль:** Етап 7 — оцінювання, тестування та безпека

## Підсумок

| Перевірка | Статус | Результат |
|---|---|---|
| Unit/integration tests | PASS | 85 tests, 26 subtests |
| Python compilation | PASS | `app`, `eval`, `tests` |
| OpenAPI contract snapshot | PASS | поточний OpenAPI відповідає snapshot |
| Main eval base k=3 | PASS | 72/72, pass^k 1.00 |
| Deferred eval k=1 | PASS | 3/3 |
| Main eval final k=3 | PASS | 72/72, pass^k 1.00 |
| Base/final comparison | PASS | 0 регресій |
| Browser smoke | PASS | ризик 100/0 і пошук повернув 6 карток |
| Dependency audit | PASS | pip-audit: no known vulnerabilities |
| Key history | PASS | початковий ключ не знайдено в Git history |
| Live Gemini | UNVERIFIED | окремо заблокований прапорцем `LIVE_TESTS=1` |

## Середовище

- Node.js: v25.6.0
- Playwright: 1.65.2
- Docker: недоступний, тому infra-tier використав in-memory/SQLite-підстановки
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
- `tests/contract/`
- `tests/validation/`
- `tests/scenario/`
- `tests/security/`
- `docs/openapi.json`

## Відомі обмеження

- Live Gemini не запускався цим офлайн-прогоном.
- Набір синтетичний і не доводить якість довільних реальних повідомлень.
- Judge не використовується, бо всі перевірювані властивості закриті кодом і схемою.
