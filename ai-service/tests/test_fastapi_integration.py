#!/usr/bin/env python3
"""
Phase 5.5 - FastAPI Integration Smoke Tests (Real Phase 5.3/5.4 Model)
========================================================================
Loads the actual serialized categorization pipeline once via FastAPI lifespan
to verify end-to-end readiness, real single/batch predictions, abstention,
requires_confirmation, backend mapping, and transaction-type guardrails.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from training.preprocessing import CANONICAL_CATEGORIES  # noqa: E402


class TestFastAPIRealModelIntegration(unittest.TestCase):
    """End-to-end API suite sharing one lifespan-loaded production model instance."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = create_app(Settings(ai_log_level="WARNING"))
        cls._client_cm = TestClient(cls._app)
        cls.client = cls._client_cm.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._client_cm.__exit__(None, None, None)

    def test_real_model_health_endpoint(self) -> None:
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "healthy")
        self.assertTrue(body["model_loaded"])
        self.assertTrue(body["model_ready"])
        self.assertEqual(body["model_name"], "LogisticRegression_Calibrated")

    def test_real_single_high_confidence_prediction(self) -> None:
        res = self.client.post(
            "/api/v1/categorize",
            json={"description": "Netflix monthly subscription", "transaction_type": "EXPENSE"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["description"], "Netflix monthly subscription")
        self.assertEqual(body["predicted_category"], "Entertainment")
        self.assertEqual(body["backend_category"], "Entertainment")
        self.assertEqual(body["prediction_status"], "HIGH_CONFIDENCE")
        self.assertAlmostEqual(body["confidence"], 0.9441, places=4)
        self.assertFalse(body["requires_confirmation"])
        self.assertFalse(body["is_abstained"])
        self.assertTrue(body["type_compatible"])

    def test_real_requires_confirmation_and_abstention(self) -> None:
        res_conf = self.client.post(
            "/api/v1/categorize",
            json={"description": "a", "transaction_type": "EXPENSE"},
        )
        self.assertEqual(res_conf.status_code, 200)
        conf_body = res_conf.json()
        self.assertIn(conf_body["predicted_category"], CANONICAL_CATEGORIES)
        self.assertEqual(conf_body["prediction_status"], "REQUIRES_CONFIRMATION")
        self.assertTrue(conf_body["requires_confirmation"])
        self.assertFalse(conf_body["is_abstained"])

        res_abs = self.client.post(
            "/api/v1/categorize",
            json={"description": "Zylker QuantumMart XYZ987", "transaction_type": "EXPENSE"},
        )
        self.assertEqual(res_abs.status_code, 200)
        abs_body = res_abs.json()
        self.assertEqual(abs_body["predicted_category"], "Uncategorized")
        self.assertIsNone(abs_body["backend_category"])
        self.assertEqual(abs_body["prediction_status"], "UNCERTAIN_ABSTAIN")
        self.assertTrue(abs_body["requires_confirmation"])
        self.assertTrue(abs_body["is_abstained"])

    def test_real_batch_ordered_predictions_and_type_guardrail(self) -> None:
        res = self.client.post(
            "/api/v1/categorize/batch",
            json={
                "items": [
                    {"description": "1kg atta and vegetables grocery", "transaction_type": "EXPENSE"},
                    {"description": "Netflix monthly subscription", "transaction_type": "INCOME"},
                    {"description": "Masala dosa filter coffee breakfast"},
                ]
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 3)
        results = body["results"]

        self.assertEqual(results[0]["predicted_category"], "Groceries")
        self.assertEqual(results[0]["backend_category"], "Groceries")
        self.assertEqual(results[0]["prediction_status"], "HIGH_CONFIDENCE")

        # Entertainment predicted from text conflicts with INCOME -> abstains cleanly without category leakage
        self.assertEqual(results[1]["predicted_category"], "Uncategorized")
        self.assertIsNone(results[1]["backend_category"])
        self.assertEqual(results[1]["prediction_status"], "UNCERTAIN_ABSTAIN")
        self.assertTrue(results[1]["is_abstained"])
        self.assertTrue(results[1]["requires_confirmation"])
        self.assertFalse(results[1]["type_compatible"])

        # Dining & Takeout maps cleanly to seeded backend "Dining & Food"
        self.assertEqual(results[2]["predicted_category"], "Dining & Takeout")
        self.assertEqual(results[2]["backend_category"], "Dining & Food")
        self.assertEqual(results[2]["prediction_status"], "HIGH_CONFIDENCE")


if __name__ == "__main__":
    unittest.main()
