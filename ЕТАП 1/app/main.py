import re
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator


app = FastAPI(title="SignalCheck")
INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"


class AnalyzeRequest(BaseModel):
    text: str = Field(min_length=12, max_length=5000)

    @field_validator("text")
    @classmethod
    def require_nonblank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Встав текст повідомлення")
        return value.strip()


SignalCategory = Literal[
    "urgency",
    "payment",
    "credentials",
    "off_platform",
    "too_good",
]

SIGNAL_RULES: list[tuple[SignalCategory, str, re.Pattern, int]] = [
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


def _is_negated_advice(text: str, position: int) -> bool:
    prefix = text[max(0, position - 70):position]
    return bool(ADVICE_NEGATION.search(prefix))


def analyze(request: AnalyzeRequest) -> dict:
    indicators = []
    for category, label, pattern, weight in SIGNAL_RULES:
        match = next(
            (
                item for item in pattern.finditer(request.text)
                if not _is_negated_advice(request.text, item.start())
            ),
            None,
        )
        if match:
            indicators.append({
                "category": category,
                "label": label,
                "evidence": match.group(0),
                "weight": weight,
            })

    score = min(100, sum(item["weight"] for item in indicators) * 20)
    if any(item["category"] == "credentials" for item in indicators) or score >= 80:
        risk_level = "high"
    elif indicators:
        risk_level = "medium"
    else:
        risk_level = "low"

    next_steps = [
        CATEGORY_ADVICE[item["category"]]
        for item in indicators
    ]
    if not next_steps:
        next_steps = [
            "Не знайдено відомих сигналів, але це не гарантує безпечність.",
            "Перевір відправника й будь-які прохання про оплату через офіційний канал.",
        ]

    return {
        "risk_level": risk_level,
        "risk_label": RISK_LABELS[risk_level],
        "score": score,
        "indicators": indicators,
        "next_steps": next_steps,
        "disclaimer": "Це попередня перевірка, а не підтвердження шахрайства. Остаточне рішення — за тобою.",
    }


@app.get("/", response_class=HTMLResponse)
def page() -> str:
    return INDEX_PAGE.read_text(encoding="utf-8")


@app.post("/api/analyze")
def api_analyze(request: AnalyzeRequest) -> dict:
    return analyze(request)
