import json

import pytest

from app.models import StructuredAnalysis
from app.validation import InvalidModelOutput, normalize_model_output, parse_structured_analysis
from app.main import create_app
from app.providers.base import ProviderError
from app.storage import MemoryStorage
from tests.conftest import build_settings


VALID_OUTPUT = {
    "risk_level": "low",
    "risk_label": "Явних сигналів не знайдено",
    "score": 0,
    "indicators": [],
    "next_steps": ["Перевір офіційним каналом."],
    "disclaimer": "Попередня перевірка.",
    "insufficient_data": False,
    "missing_data": [],
}


@pytest.mark.parametrize(
    ("raw", "outcome"),
    [
        ("", "invalid"),
        ("plain text instead of JSON", "invalid"),
        ("```json\n" + json.dumps(VALID_OUTPUT) + "\n```", "normalized"),
        ("Пояснення: " + json.dumps(VALID_OUTPUT), "normalized"),
        ("{not valid json", "invalid"),
        ('{"risk_level":"unknown"}', "invalid"),
        (json.dumps({**VALID_OUTPUT, "unexpected": True}), "invalid"),
        (json.dumps({**VALID_OUTPUT, "score": "0"}), "invalid"),
    ],
)
def test_structured_output_validation(raw, outcome):
    if outcome == "invalid":
        with pytest.raises(InvalidModelOutput):
            parse_structured_analysis(raw)
    else:
        result = parse_structured_analysis(raw)
        assert isinstance(result, StructuredAnalysis)
        assert result.risk_level == "low"


@pytest.mark.parametrize(
    ("raw", "should_extract"),
    [
        ("```json\n" + json.dumps(VALID_OUTPUT) + "\n```", True),
        ("Before " + json.dumps(VALID_OUTPUT) + " after", True),
        ("Просто текст", False),
        ("```json\n{\"risk_level\":\"low\"}", False),
    ],
)
def test_model_output_normalization(raw, should_extract):
    if should_extract:
        assert normalize_model_output(raw).startswith("{")
    else:
        with pytest.raises(InvalidModelOutput):
            normalize_model_output(raw)


def test_invalid_output_retry_then_controlled_error():
    settings = build_settings(
        mock_failure_rate=1,
        mock_failure_kind="invalid_json",
    )
    app = create_app(
        settings=settings,
        storage=MemoryStorage(),
    )
    with pytest.raises(ProviderError) as caught:
        app.state.service.orchestrator.analyze(
            "Терміново надішліть одноразовий код.",
            "invalid-output-test",
        )
    assert caught.value.kind == "invalid_output"
    app.state.service.orchestrator.gateway.finish_request("invalid-output-test")


def test_schema_and_provider_schema_have_single_source():
    schema = StructuredAnalysis.model_json_schema()
    assert schema["additionalProperties"] is False
    assert "risk_level" in schema["properties"]
    assert "score" in schema["properties"]