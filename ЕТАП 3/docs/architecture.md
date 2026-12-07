# Архітектура SignalCheck — ПР14/ПР15

Суцільні лінії та позначка **зараз** описують реалізовані компоненти. Пунктир і позначка **пізніше** — зарезервовані місця наступних етапів.

## Контекст

```mermaid
flowchart LR
    User[Людина: вставляє текст і вирішує, як діяти]
    System[SignalCheck]
    Provider[Підставний провайдер: зараз]
    Gemini[Gemini API: OpenAI-сумісний провайдер, ПР15]
    Search[Індекс перевірених порад: пізніше, ПР16]

    User -->|HTTP/JSON у браузері| System
    System -->|внутрішній контракт ProviderRequest/ProviderResponse| Provider
    System -.->|HTTPS/JSON, явний live-режим| Gemini
    System -.->|внутрішній пошуковий контракт| Search
```

## Контейнери

```mermaid
flowchart LR
    Browser[Інтерфейс у браузері<br/>HTML/CSS/JavaScript]
    API[FastAPI: контролер і прикладний сервіс]
    Orchestration[Оркестрація<br/>схема та перевірка цитат]
    Gateway[Шлюз провайдера<br/>модель, timeout, помилки]
    Contract[Абстракція Provider]
    Mock[MockProvider<br/>локальний baseline]
    Gemini[OpenAICompatibleProvider<br/>Gemini або локальна модель]
    Recorded[RecordedProvider<br/>replay/record]
    SQLite[(SQLite<br/>метадані, без тексту)]
    Index[(Індекс порад<br/>планується в ПР16)]

    Browser -->|HTTP/JSON| API
    API -->|виклик сервісу| Orchestration
    Orchestration -->|ProviderRequest/Response| Gateway
    Gateway -->|контракт Python| Contract
    Contract -->|зараз| Mock
    Contract -->|real/live| Gemini
    Contract -->|offline| Recorded
    API -->|SQL| SQLite
    Orchestration -.->|контракт пошуку, пізніше| Index
```

### Межа моделі, коду й людини

| Крок | Виконавець | Перевірка |
|---|---|---|
| Вставити повідомлення й надіслати запит | Людина | UI показує введений текст і стан запиту |
| Перевірити довжину, формат і допустимі категорії | Код | Pydantic-моделі на межі HTTP і провайдера |
| Запропонувати структурований аналіз | Вибраний провайдер | JSON-схема, дозволені категорії та точна перевірка кожної цитати у вхідному тексті |
| Узгодити сигнали, ваги, рівень ризику й поради | Код після будь-якого провайдера | Детерміновані правила доповнюють сигнали моделі; фінальна оцінка й поради обчислюються кодом |
| Обрати наступну дію | Людина | Система нічого не відкриває й не надсилає автоматично |

ПР15 реалізує справжню модель через OpenAI-сумісний протокол. Для мережі потрібні явні
`LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL` і `LLM_API_KEY`. Записаний провайдер відтворює
раніше успішні або контрольовані відповіді без мережі. Семантичний індекс — майбутній ПР16.

## Шари сервера

| Шар | Модуль | Обов'язок |
|---|---|---|
| Контролер | `app/main.py` | Маршрути, request ID, перевірка входу, HTTP-статуси й формат помилок |
| Прикладний сервіс | `app/service.py` | Запускає сценарій і зберігає лише метадані |
| Оркестрація | `app/orchestration.py` | Перевіряє JSON-схему, дозволені значення та точність цитат; узгоджує модельні сигнали з локальним baseline |
| Шлюз | `app/gateway.py` | Передає запит вибраному провайдеру, застосовує timeout і журналює метадані |
| Абстракція провайдера | `app/providers/base.py` | Спільний контракт запиту, відповіді та помилки |
| Провайдер | `app/providers/mock.py`, `app/providers/openai_compat.py`, `app/providers/recorded.py` | Локальний mock, live OpenAI-сумісний API або replay записів |
| Конфігурація | `app/settings.py` | Одноразове читання й перевірка параметрів середовища |
| Моделі | `app/models.py` | HTTP, provider, storage і structured-output схеми |
| Сховище | `app/storage.py` | SQLite та тимчасова реалізація в пам'яті для тестів |
| Телеметрія | `app/telemetry.py` | JSON-події з єдиним request ID, без тексту й секретів |
