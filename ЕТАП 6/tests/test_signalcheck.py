import json
import unittest

from pydantic import ValidationError

from app.main import AnalyzeRequest, analyze, page
from eval.run import CASES_PATH, evaluate_case


class SignalCheckTests(unittest.TestCase):
    def test_detects_credential_request_with_exact_evidence(self):
        request = AnalyzeRequest(
            text="Терміново надішліть одноразовий код із SMS для відновлення доступу."
        )

        result = analyze(request)

        self.assertEqual(result["risk_level"], "high")
        self.assertIn("credentials", {item["category"] for item in result["indicators"]})
        self.assertTrue(all(item["evidence"] in request.text for item in result["indicators"]))

    def test_does_not_flag_negated_security_advice(self):
        request = AnalyzeRequest(
            text="Банк нагадує: нікому не повідомляйте код із SMS або CVV. Банк не проситиме пароль."
        )

        result = analyze(request)

        self.assertEqual(result["risk_level"], "low")
        self.assertEqual(result["indicators"], [])

    def test_detects_external_payment_signals(self):
        request = AnalyzeRequest(
            text="Відкрийте посилання для оплати та внесіть передоплату на картку."
        )

        result = analyze(request)

        self.assertEqual(result["risk_level"], "high")
        self.assertEqual(
            {item["category"] for item in result["indicators"]},
            {"payment", "off_platform"},
        )

    def test_blank_and_oversized_inputs_are_rejected(self):
        for text in ("              ", "x" * 5001):
            with self.subTest(length=len(text)):
                with self.assertRaises(ValidationError):
                    AnalyzeRequest(text=text)

    def test_eval_cases_all_pass(self):
        cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 10)
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual(evaluate_case(case), [])

    def test_homepage_uses_new_project_name(self):
        html = page()
        self.assertIn("SignalCheck", html)


if __name__ == "__main__":
    unittest.main()
