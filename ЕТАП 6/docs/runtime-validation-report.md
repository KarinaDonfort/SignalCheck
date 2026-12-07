# Runtime Validation Report — ПР18

**Дата:** 7 грудня 2026 року
**Ціль:** Етап 6 — стійкість і спостережуваність
**Режим:** офлайн mock/fixed, без live-викликів Gemini

## Підсумок

| Перевірка | Статус | Результат |
|---|---|---|
| Unit/integration tests | PASS | 57 tests, 12 subtests |
| Python compilation | PASS | `app`, `eval`, `tests` |
| Offline mock eval | PASS | 10/10 кейсів |
| Replay cache parity | PASS | 10/10 випадків |
| Fault injection | PASS | 6/6 режимів збоїв |
| Browser loading-state smoke | PASS | фаза очікування, таймер, завершення |
| Live Gemini smoke | UNVERIFIED | раніше два запити — `503`, фінальний — `504 timeout` через 140.962 s |

## Реалізоване

- Shared deadline для всіх викликів і спільного запиту.
- Обмежені повтори лише для retryable-помилок.
- `Retry-After`, jitter і повага до дедлайну.
- In-memory circuit breaker для провайдера та пошуку порад.
- Денний call/cost budget із консервативною резервною оцінкою.
- Ліміт одночасних викликів і черги.
- Клієнтський sliding-window rate limit із `Retry-After`.
- Централізований каталог помилок і стандартизована HTTP-оболонка.
- Локальний fallback із явним `provider_kind=degraded`.
- TTL-кеш і обмеження розміру кешу пошуку порад.
- Ротація журналу, privacy allowlist і безпечні повідомлення про помилки.
- Аналізатор JSONL телеметрії та офлайнові звіти replay/fault injection.
- Покращений стан завантаження з анімацією, фазами й таймером.
- Розширено локальний корпус порад до 18 записів; пошук повертає до 6 тематичних результатів.
- Локальний `.env` виключений із Git. Поточний локальний сервер налаштовано
  на Gemini 3.8 Flash із однією спробою на запит і бюджетом $0.01.

## Відомі межі

- Budget, rate limit, circuit breaker і кеш process-local/in-memory.
- Для кількох worker-процесів потрібне спільне Redis-подібне сховище.
- Live Gemini не підтвердив успішну генерацію після змін.
- Live smoke test-и повернули `503`/`504`; фінальний Gemini 3.8 timeout тривав 140.962 s.
- Live latency, recall і фактична вартість Gemini лишаються непідтвердженими.
- Тест fault injection моделює класи помилок mock-провайдером, а не реальний мережевий розрив.

## Команда перевірки

```powershell
python -m pytest -q
python -m compileall -q app eval tests
python -m eval.run --target mock --cases eval/cases.json --k 3 --no-judge
python -m eval.replay_compare --cases eval/advice_cases.json --out docs/replay-report.json
python -m eval.fault_injection --out docs/fault-injection-report.json
```
