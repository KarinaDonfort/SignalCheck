from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorDefinition:
    status_code: int
    retryable: bool
    message: str


ERROR_CATALOG: dict[str, ErrorDefinition] = {
    "unauthorized": ErrorDefinition(401, False, "Потрібен код доступу."),
    "validation_error": ErrorDefinition(422, False, "Перевір поля вводу."),
    "client_rate_limit": ErrorDefinition(429, True, "Забагато запитів. Спробуй пізніше."),
    "rate_limit": ErrorDefinition(429, True, "Забагато запитів; спробуй пізніше."),
    "budget": ErrorDefinition(429, False, "Досягнуто денний ліміт."),
    "call_limit": ErrorDefinition(429, False, "Досягнуто межу звертань для перевірки."),
    "timeout": ErrorDefinition(504, True, "Час очікування провайдера вичерпано."),
    "deadline_exceeded": ErrorDefinition(504, True, "Час на перевірку вичерпано."),
    "unavailable": ErrorDefinition(503, True, "Залежність тимчасово недоступна."),
    "provider_unavailable": ErrorDefinition(503, True, "Провайдер тимчасово недоступний."),
    "advice_unavailable": ErrorDefinition(503, True, "Пошук порад тимчасово недоступний."),
    "circuit_open": ErrorDefinition(503, True, "Залежність тимчасово недоступна."),
    "concurrency_limit": ErrorDefinition(503, True, "Зараз забагато одночасних перевірок."),
    "service_unavailable": ErrorDefinition(503, True, "Сервіс тимчасово недоступний."),
    "storage_unavailable": ErrorDefinition(503, True, "Сховище тимчасово недоступне."),
    "provider_interrupted": ErrorDefinition(503, True, "Відповідь провайдера перервалася."),
    "auth": ErrorDefinition(502, False, "Помилка автентифікації провайдера."),
    "bad_request": ErrorDefinition(400, False, "Некоректний запит."),
    "provider_bad_request": ErrorDefinition(502, False, "Провайдер відхилив запит."),
    "invalid_output": ErrorDefinition(502, False, "Провайдер повернув невалідний результат."),
    "idempotency_conflict": ErrorDefinition(409, False, "Запит конфліктує з попереднім."),
    "conflict": ErrorDefinition(409, False, "Запит конфліктує з поточним станом."),
    "not_found": ErrorDefinition(404, False, "Ресурс не знайдено."),
    "job_capacity": ErrorDefinition(503, True, "Наразі забагато активних завдань."),
    "method_not_allowed": ErrorDefinition(405, False, "Метод запиту не підтримується."),
    "http_error": ErrorDefinition(400, False, "Запит не може бути виконаний."),
    "cancelled": ErrorDefinition(409, False, "Завдання скасовано."),
    "internal": ErrorDefinition(500, True, "Не вдалося виконати запит. Спробуй пізніше."),
}
