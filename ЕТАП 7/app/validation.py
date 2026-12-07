import json
import re

from pydantic import ValidationError

from app.models import StructuredAnalysis


class InvalidModelOutput(ValueError):
    pass


def normalize_model_output(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidModelOutput("Порожня або неструктурована відповідь")
    text = raw.strip()
    fenced = re.fullmatch(
        r"```(?:json)?\s*(.*?)\s*```",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fenced:
        text = fenced.group(1).strip()
    elif text.startswith("```") or text.endswith("```"):
        raise InvalidModelOutput("Неповний блок коду")
    if "{" not in text or "}" not in text:
        raise InvalidModelOutput("Відповідь не містить JSON-об'єкта")
    start = text.find("{")
    end = text.rfind("}")
    return text[start:end + 1].strip()


def parse_structured_analysis(raw: str) -> StructuredAnalysis:
    normalized = normalize_model_output(raw)
    try:
        payload = json.loads(normalized)
        if not isinstance(payload, dict):
            raise InvalidModelOutput("JSON має бути об'єктом")
        return StructuredAnalysis.model_validate(payload)
    except (json.JSONDecodeError, ValidationError) as error:
        raise InvalidModelOutput("Невалідна структура відповіді") from error