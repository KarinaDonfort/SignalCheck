import re

from app.models import Indicator, StructuredAnalysis


SIGNAL_RULES: list[tuple[str, str, re.Pattern, int]] = [
    (
        "credentials",
        "Запит секретних даних",
        re.compile(
            r"\b(?:код\s*(?:із|з)\s*sms|одноразов(?:ий|ого)\s+код|"
            r"код\s+підтвердження|cvv|cvc|pin(?:-код)?|пароль|дані\s+картки)\b",
            re.IGNORECASE,
        ),
        4,
    ),
    (
        "payment",
        "Нетипова передоплата або переказ",
        re.compile(
            r"\b(?:передоплат\w*|аванс\w*|завдаток|"
            r"переказ\w*\s+(?:на|за)|надішліть\s+гроші|"
            r"оплатити\s+доставк\w*|оплатіть\s+доставк\w*|"
            r"комісі\w*\s+за\s+отримання|на\s+картку)\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (
        "off_platform",
        "Перехід за зовнішнім посиланням або в інший канал",
        re.compile(
            r"\b(?:перейдіть|переходьте|відкрийте)\s+за\s+посиланням|"
            r"\bпосилання\s+для\s+оплат\w*|"
            r"\bпишіть\s+(?:у|в)\s+(?:telegram|телеграм|viber|вайбер|whatsapp)|"
            r"\bпоза\s+(?:платформою|майданчиком)\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (
        "too_good",
        "Нереалістична обіцянка вигоди",
        re.compile(
            r"\b(?:гарантован\w*\s+(?:дохід|прибуток)|"
            r"100\s*%\s*(?:прибуток|дохід)|без\s+ризику|"
            r"без\s+вкладень|заробіток\s+\d+\s*%)\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (
        "urgency",
        "Тиск і штучна терміновість",
        re.compile(
            r"\b(?:терміново|негайно|лише\s+сьогодні|тільки\s+сьогодні|"
            r"до\s+кінця\s+дня|залишило(?:сь|ся)\s+\d+\s+хвилин\w*|"
            r"протягом\s+\d+\s+хвилин\w*|дійте\s+зараз|"
            r"останній\s+шанс)\b",
            re.IGNORECASE,
        ),
        1,
    ),
]

ADVICE_NEGATION = re.compile(
    r"\bне\s+(?:повідомляйте|передавайте|надсилайте|вводьте|"
    r"диктуйте|просіть|проситиме|переходьте)\b[^.!?]{0,50}$",
    re.IGNORECASE,
)

CATEGORY_ADVICE = {
    "credentials": "Не передавай SMS-коди, паролі, PIN або CVV. Перевір інформацію через офіційний застосунок чи номер.",
    "payment": "Не переказуй передоплату незнайомцю. Перевір умови оплати безпосередньо на платформі.",
    "off_platform": "Не вводь платіжні дані на сторонніх сторінках і не переходь у зовнішній чат для оплати.",
    "too_good": "Перевір пропозицію та продавця через незалежні джерела; не покладайся лише на обіцянку вигоди.",
    "urgency": "Не поспішай через тиск у повідомленні. Зв'яжися з установою чи сервісом через офіційний канал.",
}

RISK_LABELS = {
    "low": "Явних сигналів не знайдено",
    "medium": "Є сигнали для перевірки",
    "high": "Є серйозний сигнал ризику",
}
CATEGORY_WEIGHTS = {
    category: weight
    for category, _, _, weight in SIGNAL_RULES
}
CATEGORY_ORDER = [category for category, _, _, _ in SIGNAL_RULES]


def _is_negated_advice(text: str, position: int) -> bool:
    prefix = text[max(0, position - 70):position]
    return bool(ADVICE_NEGATION.search(prefix))


def analyze_text(text: str) -> StructuredAnalysis:
    indicators: list[Indicator] = []
    for category, label, pattern, weight in SIGNAL_RULES:
        match = next(
            (
                item for item in pattern.finditer(text)
                if not _is_negated_advice(text, item.start())
            ),
            None,
        )
        if match:
            indicators.append(
                Indicator(
                    category=category,
                    label=label,
                    evidence=match.group(0),
                    weight=weight,
                )
            )

    return _build_analysis(indicators)


def _indicator_category_matches_text(category: str, evidence: str) -> bool:
    evidence_lower = evidence.lower()
    patterns = {
        "credentials": (
            r"\b(?:sms-код|одноразов\w*\s+код|код\s+підтвердження|"
            r"cvv|cvc|pin|пароль|дані\s+картки)\b"
        ),
        "payment": (
            r"\b(?:передоплат\w*|аванс\w*|завдаток|переказ\w*|"
            r"оплат\w*|комісі\w*|на\s+картку)\b"
        ),
        "off_platform": (
            r"\b(?:посилання|перейдіть|переходьте|відкрийте|telegram|"
            r"телеграм|viber|вайбер|whatsapp|поза\s+платформою|"
            r"поза\s+майданчиком)\b"
        ),
        "too_good": (
            r"\b(?:гарантован\w*|100\s*%|без\s+ризику|без\s+вкладень|"
            r"заробіток|прибуток|дохід)\b"
        ),
        "urgency": (
            r"\b(?:терміново|негайно|лише\s+сьогодні|тільки\s+сьогодні|"
            r"залишило(?:сь|ся)|до\s+кінця\s+дня|останній\s+шанс|дійте\s+зараз)\b"
        ),
    }
    pattern = patterns.get(category)
    return bool(pattern and re.search(pattern, evidence_lower, re.IGNORECASE))


def reconcile_analysis(
    text: str,
    proposed: StructuredAnalysis,
) -> StructuredAnalysis:
    indicators_by_category: dict[str, Indicator] = {}
    for indicator in proposed.indicators:
        if not _indicator_category_matches_text(indicator.category, indicator.evidence):
            continue
        indicators_by_category.setdefault(
            indicator.category,
            Indicator(
                category=indicator.category,
                label=indicator.label,
                evidence=indicator.evidence,
                weight=CATEGORY_WEIGHTS[indicator.category],
            ),
        )

    for indicator in analyze_text(text).indicators:
        indicators_by_category[indicator.category] = indicator

    indicators = [
        indicators_by_category[category]
        for category in CATEGORY_ORDER
        if category in indicators_by_category
    ]
    return _build_analysis(
        indicators,
        insufficient_data=proposed.insufficient_data,
        missing_data=proposed.missing_data,
    )


def _build_analysis(
    indicators: list[Indicator],
    *,
    insufficient_data: bool = False,
    missing_data: list[str] | None = None,
) -> StructuredAnalysis:
    weight_sum = sum(item.weight for item in indicators)
    has_credentials = any(item.category == "credentials" for item in indicators)
    if not has_credentials and weight_sum >= 5:
        score = 70
    else:
        score = min(100, weight_sum * 20)
    if any(item.category == "credentials" for item in indicators) or score >= 80:
        risk_level = "high"
    elif indicators:
        risk_level = "medium"
    else:
        risk_level = "low"

    next_steps = [
        CATEGORY_ADVICE[item.category]
        for item in indicators
    ]
    if not next_steps:
        next_steps = [
            "Не знайдено відомих сигналів, але це не гарантує безпечність.",
            "Перевір відправника й будь-які прохання про оплату через офіційний канал.",
        ]

    return StructuredAnalysis(
        risk_level=risk_level,
        risk_label=RISK_LABELS[risk_level],
        score=score,
        indicators=indicators,
        next_steps=next_steps,
        disclaimer=(
            "Це попередня перевірка, а не підтвердження шахрайства. "
            "Остаточне рішення — за тобою."
        ),
        insufficient_data=insufficient_data,
        missing_data=missing_data or [],
    )
