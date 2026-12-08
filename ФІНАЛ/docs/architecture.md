# Архітектура SignalCheck — ПР14/ПР15/ПР16/ПР17

Суцільні лінії описують реалізовані компоненти; пунктир позначає зовнішній виклик Gemini.

## Контекст

```mermaid
flowchart LR
    User[Людина: вставляє текст і вирішує, як діяти]
    System[SignalCheck]
    Provider[Підставний провайдер: зараз]
    Gemini[Gemini API: OpenAI-сумісний провайдер, ПР15]
    Search[Локальна база та MiniLM-пошук порад: ПР16]

    User -->|HTTP/JSON у браузері| System
    System -->|внутрішній контракт ProviderRequest/ProviderResponse| Provider
    System -.->|HTTPS/JSON, явний live-режим| Gemini
    System -->|локальний embedding-пошук і URL джерела| Search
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
    Advice[AdviceSearchService<br/>FastEmbed + MiniLM]
    Index[(Локальний JSON-корпус<br/>перевірені поради й джерела)]
    Jobs[AnalysisJobs<br/>ThreadPoolExecutor + SSE]
    JobMemory[(Оперативна пам'ять<br/>job/result до 30 хвилин)]

    Browser -->|HTTP/JSON + authorized polling| API
    API -->|виклик сервісу| Orchestration
    API -->|створення, читання, скасування| Jobs
    Jobs -->|виклик у worker| Orchestration
    Jobs -->|ephemeral state| JobMemory
    Orchestration -->|ProviderRequest/Response| Gateway
    Gateway -->|контракт Python| Contract
    Contract -->|зараз| Mock
    Contract -->|real/live| Gemini
    Contract -->|offline| Recorded
    API -->|SQL| SQLite
    API -->|POST /api/advice/search| Advice
    Advice -->|embedding-вектори| Index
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
раніше успішні або контрольовані відповіді без мережі. ПР16 додає окремий локальний
пошук: запит та короткі поради кодуються тією самою multilingual MiniLM-моделлю;
перший запуск завантажує її ваги, а пошукові запити не надсилаються хмарному провайдеру.
ПР17 запускає UI-аналіз через in-process job manager і потік серверних подій. Текст
існує лише у worker-пам'яті під час обробки; результат, що може містити точні цитати,
idempotency digest і job стан зберігаються в оперативній пам'яті не довше 30 хвилин
після завершення. Текст не пишеться в SQLite, телеметрію або `sessionStorage`. Після
перезапуску процесу job недоступний. Для production-кластера потрібне окреме
durable-сховище та авторизація job-власника.

## Шари сервера

| Шар | Модуль | Обов'язок |
|---|---|---|
| Контролер | `app/main.py` | Маршрути, request ID, перевірка входу, HTTP-статуси й формат помилок |
| Прикладний сервіс | `app/service.py` | Запускає сценарій і зберігає лише метадані |
| Job manager | `app/jobs.py` | In-memory lifecycle, idempotency, 30-хвилинне утримання, cancel request і replay SSE-подій |
| Оркестрація | `app/orchestration.py` | Перевіряє JSON-схему, дозволені значення та точність цитат; узгоджує модельні сигнали з локальним baseline |
| Шлюз | `app/gateway.py` | Передає запит вибраному провайдеру, застосовує timeout і журналює метадані |
| Абстракція провайдера | `app/providers/base.py` | Спільний контракт запиту, відповіді та помилки |
| Провайдер | `app/providers/mock.py`, `app/providers/openai_compat.py`, `app/providers/recorded.py` | Локальний mock, live OpenAI-сумісний API або replay записів |
| Конфігурація | `app/settings.py` | Одноразове читання й перевірка параметрів середовища |
| Моделі | `app/models.py` | HTTP, provider, storage і structured-output схеми |
| Сховище | `app/storage.py` | SQLite та тимчасова реалізація в пам'яті для тестів |
| Телеметрія | `app/telemetry.py` | JSON-події з єдиним request ID, без тексту й секретів |
| Семантичний пошук | `app/advice.py`, `app/advice_corpus.json` | Локальне embedding-ранжування до 6 тематично пов'язаних порад і повернення джерела; модель та вектори кешуються в пам'яті |
