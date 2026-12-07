# API та контракти провайдера — ПР14

Gemini-запити синхронні: окремий контрольний виклик тривав понад 90 секунд і завершився timeout замість відповіді. Вебінтерфейс тому спершу показує локальний попередній аналіз через `/api/analyze/baseline`, але `POST /api/analyze` усе ще синхронно чекає модель. Для продуктивного сценарію з такою затримкою потрібен окремий job-контракт (`202 Accepted`, перевірка стану й скасування). HTTP-заголовок `X-Request-ID` повертається для успішної та помилкової відповіді й використовується в журналах усіх шарів.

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

### `POST /api/analyze/baseline`

Повертає той самий формат результату, але використовує лише локальні
детерміновані правила й не викликає модель. Інтерфейс показує його як
попередній аналіз, поки очікує відповідь Gemini; цей результат не видається за
модельний висновок.

### `POST /api/advice/search`

Виконує семантичний пошук лише в локальній базі перевірених порад. Запит має
містити 3–500 символів; невідомі поля відхиляються. Наприклад:

```json
{"query": "Покупець надіслав посилання, щоб я отримав оплату"}
```

Успішна відповідь `200 OK` повертає до трьох результатів, ідентифікатор
multilingual MiniLM-моделі, коротке пояснення й URL джерела:

```json
{
  "model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
  "results": [
    {
      "id": "payment-link",
      "title": "Не вводь карткові дані за посиланням від покупця",
      "summary": "Для отримання переказу не потрібно вводити...",
      "source_name": "Національний банк України — #ШахрайГудбай",
      "source_url": "https://promo.bank.gov.ua/stopfraud/"
    }
  ]
}
```

Запит кодується локально; вміст повідомлень і запити не журналюються та не
зберігаються. Під час першого пошуку FastEmbed може завантажити ваги моделі з
Hugging Face; якщо модель недоступна, endpoint повертає `503 advice_unavailable`,
а не вигаданий чи порожній успішний результат. Невалідний запит повертає
`422 validation_error`.

## Контракт провайдера

`Provider.generate(ProviderRequest) -> ProviderResponse` — синхронний контракт. `ProviderRequest` має `request_id`, `text`, `model`, `timeout_s` і `schema_name`. `ProviderResponse` повертає JSON-рядок, назву провайдера й моделі, лічильники токенів та оцінку вартості за налаштованими тарифами; ціна обліковується денним бюджетом. Помилки провайдера перетворюються на `ProviderError(kind, message, retryable, status_code)`.

Успішний JSON має відповідати `StructuredAnalysis` із `app/models.py`. Оркестрація додатково перевіряє, що кожне поле `evidence` є дослівним підрядком початкового тексту. Після валідації модельні сигнали об'єднуються з локальними правилами; ваги, фінальний рівень ризику, оцінку й поради обчислює код. Некоректну схему або вигадану цитату відхилено як `502 invalid_output`.

У mock можна відтворити `timeout`, `rate_limit`, `unavailable`, `invalid_json` і `mid_stream` через `MOCK_FAILURE_RATE` та `MOCK_FAILURE_KIND`. Нульовий рівень збоїв — типовий режим. Gemini 3.8 Flash викликається через OpenAI-сумісний endpoint; URL, модель, ключ, timeout і розрахункові ціни токенів надходять із середовища. Ключ не повертається через health чи журнали.
