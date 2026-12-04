# API та контракти провайдера — ПР14

Усі операції синхронні: один локальний mock-запит триває менш як секунду. HTTP-заголовок `X-Request-ID` повертається для успішної та помилкової відповіді й використовується в журналах усіх шарів. Тривалий job-контракт не потрібен; якщо майбутній сценарій перевищить цільовий час, окремо буде спроєктовано `202 Accepted`, перевірку стану та скасування.

## HTTP

### `GET /api/health`

Liveness. Не викликає провайдера. `200 OK`:

```json
{
  "status": "ok",
  "version": "dev",
  "provider": "mock",
  "model": "signalcheck-mock-v1",
  "mode": "mock",
  "storage": "ok",
  "extra": {"index": "not_loaded"},
  "uptime_s": 12
}
```

Ключі та вміст запитів не повертаються.

### `GET /api/ready`

Readiness. Повертає ту саму схему, коли сховище готове; інакше — `503 Service Unavailable` у стандартному форматі помилки.

### `POST /api/analyze`

Запит:

```json
{"text": "Терміново надішліть одноразовий код із SMS."}
```

`text` — рядок від 12 до 5 000 символів. Невідомі поля відхиляються. Успішна відповідь `200 OK` містить `request_id`, `risk_level` (`low`, `medium`, `high`), `score` (0–100), `indicators`, `next_steps` і `disclaimer`. Кожен `indicator` має дозволену `category`, `label`, точний `evidence` і `weight`.

Помилки — однакова оболонка:

```json
{
  "error": {
    "kind": "rate_limit",
    "message": "Забагато запитів; спробуй пізніше",
    "retryable": true,
    "request_id": "..."
  }
}
```

| HTTP | `kind` | Повторювати |
|---:|---|---|
| 400 | `bad_request` | після виправлення запиту |
| 404 | `not_found` | ні |
| 405 | `method_not_allowed` | ні |
| 409 | `conflict` | після усунення конфлікту |
| 422 | `validation_error` | після виправлення вводу |
| 429 | `rate_limit` | так |
| 502 | `invalid_output` | ні |
| 503 | `provider_unavailable`, `not_implemented`, `storage_unavailable` | залежить від `retryable` |
| 504 | `timeout` | так |
| 500 | `internal_error` | так |

## Контракт провайдера

`Provider.generate(ProviderRequest) -> ProviderResponse` — синхронний контракт. `ProviderRequest` має `request_id`, `text`, `model`, `timeout_s` і `schema_name`. `ProviderResponse` повертає JSON-рядок, назву провайдера й моделі та опційні лічильники токенів і вартості. Помилки провайдера перетворюються на `ProviderError(kind, message, retryable, status_code)`.

Успішний JSON має відповідати `StructuredAnalysis` із `app/models.py`. Оркестрація додатково перевіряє, що кожне поле `evidence` є дослівним підрядком початкового тексту. Некоректну схему або вигадану цитату відхилено як `502 invalid_output`.

У mock можна відтворити `timeout`, `rate_limit`, `unavailable`, `invalid_json` і `mid_stream` через `MOCK_FAILURE_RATE` та `MOCK_FAILURE_KIND`. Нульовий рівень збоїв — типовий режим. Реальний Gemini-виклик у цьому етапі не реалізований.
