#!/usr/bin/env python3
"""
Phase 5.5 - FastAPI Service Unit & Contract Tests (DI-Isolated)
===============================================================
Covers schema validation, startup error handling, DI isolation, confidence/abstention
states, canonical-to-backend mapping, transaction-type mismatch guards, bounded
batches, timeout handling, and strict zero path/traceback leakage checks.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Optional

from fastapi.testclient import TestClient


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from app.api.dependencies import get_model_state, get_runtime_settings  # noqa: E402
from app.config import Settings  # noqa: E402
from app.core.exceptions import ModelArtifactFailureError  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.model_loader import ModelRuntimeState  # noqa: E402
from training.preprocessing import resolve_backend_category  # noqa: E402


class _StubCategorizer:
    """Fast deterministic categorizer stub injected via FastAPI DI for unit tests."""

    def __init__(self, mode: str = "normal") -> None:
        self.mode = mode
        self.classes = ["Dining & Takeout", "Entertainment", "Income / Salary", "Other / Miscellaneous"]
        self.metadata = {"selected_model": "StubCategorizer"}

    def predict_with_backend_mapping(
        self,
        description: Optional[str],
        transaction_type: Optional[str] = None,
    ) -> dict[str, Any]:
        text = "" if description is None else str(description)
        lower = text.lower()

        if self.mode == "raise" or "explode" in lower:
            raise RuntimeError(r"Simulated failure touching C:\secret\internal\path.joblib")

        if self.mode == "slow":
            time.sleep(0.15)

        if "cafe" in lower or "coffee" in lower:
            pred = "Dining & Takeout"
            status = "HIGH_CONFIDENCE"
            conf = 0.91
            req_conf = False
            reason = "High confidence dining match."
            cands = [
                {"category": "Dining & Takeout", "probability": 0.91},
                {"category": "Groceries", "probability": 0.06},
                {"category": "Income / Salary", "probability": 0.03},
            ]
        elif "salary" in lower:
            pred = "Income / Salary"
            status = "HIGH_CONFIDENCE"
            conf = 0.93
            req_conf = False
            reason = "High confidence salary match."
            cands = [
                {"category": "Income / Salary", "probability": 0.93},
                {"category": "Other / Miscellaneous", "probability": 0.05},
            ]
        elif "misc" in lower:
            pred = "Other / Miscellaneous"
            status = "HIGH_CONFIDENCE"
            conf = 0.80
            req_conf = False
            reason = "Mapped to Other / Miscellaneous."
            cands = [{"category": "Other / Miscellaneous", "probability": 0.80}]
        elif "ambiguous" in lower:
            pred = "Shopping & Retail"
            status = "REQUIRES_CONFIRMATION"
            conf = 0.52
            req_conf = True
            reason = "Moderate probability; confirmation recommended."
            cands = [
                {"category": "Shopping & Retail", "probability": 0.52},
                {"category": "Groceries", "probability": 0.31},
            ]
        else:
            pred = "Uncategorized"
            status = "UNCERTAIN_ABSTAIN"
            conf = 0.28
            req_conf = True
            reason = "Low probability; abstained safely."
            cands = []

        mapping = resolve_backend_category(pred, transaction_type=transaction_type)
        if not mapping["type_compatible"] and pred != "Uncategorized":
            status = "REQUIRES_CONFIRMATION"
            req_conf = True
            reason = str(mapping["reason"])

        return {
            "raw_description": text,
            "normalized_description": lower.strip(),
            "predicted_category": pred,
            "status": status,
            "requires_confirmation": req_conf,
            "score_type": "calibrated_probability",
            "confidence_score": conf,
            "decision_margin": 0.25,
            "top_candidates": cands,
            "reason": reason,
            "backend_mapping": mapping,
        }


def _assert_no_sensitive_leakage(testcase: unittest.TestCase, body_text: str) -> None:
    forbidden = ("Traceback", "File \"", "C:\\", "/Users/", ".joblib", "categorization_pipeline")
    for token in forbidden:
        testcase.assertNotIn(token, body_text, f"Sensitive leakage detected: {token}")


class TestFastAPIUnitAndContract(unittest.TestCase):
    def _create_stub_client(
        self,
        *,
        mode: str = "normal",
        ready: bool = True,
        max_batch_size: int = 3,
        timeout_seconds: float = 5.0,
    ) -> TestClient:
        settings = Settings(
            ai_max_batch_size=max_batch_size,
            ai_request_timeout_seconds=timeout_seconds,
            ai_log_level="WARNING",
        )
        app = create_app(settings_override=settings)
        stub_state = ModelRuntimeState(
            categorizer=_StubCategorizer(mode=mode) if ready else None,
            model_loaded=ready,
            model_ready=ready,
            model_name="StubCategorizer" if ready else None,
            startup_error_code=None if ready else "NOT_READY",
        )
        app.dependency_overrides[get_model_state] = lambda: stub_state
        app.dependency_overrides[get_runtime_settings] = lambda: settings
        # Bypass real lifespan artifact loading for fast DI unit isolation.
        return TestClient(app, raise_server_exceptions=False)

    def test_startup_fails_clearly_when_model_missing_or_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            missing_settings = Settings(
                ai_model_path=str(tmp / "missing.joblib"),
                ai_metadata_path=str(tmp / "missing.json"),
                ai_fail_fast_on_startup=True,
                ai_log_level="WARNING",
            )
            with self.assertRaises(ModelArtifactFailureError):
                with TestClient(create_app(settings_override=missing_settings)):
                    pass

            bad_model = tmp / "bad.joblib"
            bad_model.write_text("not a pickle", encoding="utf-8")
            bad_meta = tmp / "meta.json"
            bad_meta.write_text(json.dumps({"canonical_classes": []}), encoding="utf-8")
            corrupt_settings = Settings(
                ai_model_path=str(bad_model),
                ai_metadata_path=str(bad_meta),
                ai_fail_fast_on_startup=True,
                ai_log_level="WARNING",
            )
            with self.assertRaises(ModelArtifactFailureError):
                with TestClient(create_app(settings_override=corrupt_settings)):
                    pass

    def test_degraded_startup_exposes_unready_health_and_503_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            settings = Settings(
                ai_model_path=str(tmp / "missing.joblib"),
                ai_metadata_path=str(tmp / "missing.json"),
                ai_fail_fast_on_startup=False,
                ai_log_level="WARNING",
            )
            with TestClient(create_app(settings_override=settings)) as client:
                health = client.get("/health")
                self.assertEqual(health.status_code, 503)
                payload = health.json()
                self.assertEqual(payload["status"], "unavailable")
                self.assertFalse(payload["model_loaded"])
                self.assertFalse(payload["model_ready"])
                _assert_no_sensitive_leakage(self, health.text)

                single = client.post("/api/v1/categorize", json={"description": "Coffee"})
                self.assertEqual(single.status_code, 503)
                self.assertEqual(single.json()["error_code"], "MODEL_NOT_READY")
                _assert_no_sensitive_leakage(self, single.text)

    def test_health_ready_and_swagger_endpoints(self) -> None:
        client = self._create_stub_client()
        health = client.get("/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertEqual(body["status"], "healthy")
        self.assertTrue(body["model_loaded"])
        self.assertTrue(body["model_ready"])
        self.assertEqual(body["api_version"], "1.0.0")
        _assert_no_sensitive_leakage(self, health.text)

        docs = client.get("/docs")
        self.assertEqual(docs.status_code, 200)
        openapi = client.get("/openapi.json")
        self.assertEqual(openapi.status_code, 200)
        paths = openapi.json()["paths"]
        self.assertIn("/health", paths)
        self.assertIn("/api/v1/categorize", paths)
        self.assertIn("/api/v1/categorize/batch", paths)

    def test_prediction_statuses_and_category_mapping(self) -> None:
        client = self._create_stub_client()

        # High confidence + backend name normalization (Dining & Takeout -> Dining & Food)
        res_hi = client.post(
            "/api/v1/categorize",
            json={"description": "Morning Cafe", "transaction_type": "EXPENSE"},
        )
        self.assertEqual(res_hi.status_code, 200)
        hi = res_hi.json()
        self.assertEqual(hi["description"], "Morning Cafe")
        self.assertEqual(hi["predicted_category"], "Dining & Takeout")
        self.assertEqual(hi["backend_category"], "Dining & Food")
        self.assertEqual(hi["prediction_status"], "HIGH_CONFIDENCE")
        self.assertFalse(hi["requires_confirmation"])
        self.assertFalse(hi["is_abstained"])
        # Conflicting Income candidate must be filtered out for EXPENSE
        self.assertTrue(all(c["category"] != "Income / Salary" for c in hi["top_candidates"]))

        # Income / Salary -> Salary when transaction_type is INCOME
        res_inc = client.post(
            "/api/v1/categorize",
            json={"description": "Monthly Salary", "transaction_type": "INCOME"},
        )
        self.assertEqual(res_inc.status_code, 200)
        self.assertEqual(res_inc.json()["backend_category"], "Salary")

        # Other / Miscellaneous adapts cleanly to EXPENSE vs INCOME
        res_misc_exp = client.post(
            "/api/v1/categorize",
            json={"description": "Misc expense item", "transaction_type": "EXPENSE"},
        )
        res_misc_inc = client.post(
            "/api/v1/categorize",
            json={"description": "Misc income credit", "transaction_type": "INCOME"},
        )
        self.assertEqual(res_misc_exp.json()["backend_category"], "Other Expense")
        self.assertEqual(res_misc_inc.json()["backend_category"], "Other Income")

        # Requires confirmation
        res_confirm = client.post(
            "/api/v1/categorize",
            json={"description": "Ambiguous vendor item", "transaction_type": "EXPENSE"},
        )
        self.assertEqual(res_confirm.status_code, 200)
        conf_body = res_confirm.json()
        self.assertEqual(conf_body["prediction_status"], "REQUIRES_CONFIRMATION")
        self.assertTrue(conf_body["requires_confirmation"])
        self.assertFalse(conf_body["is_abstained"])

        # Abstention
        res_abs = client.post(
            "/api/v1/categorize",
            json={"description": "Unknown mystery payment", "transaction_type": "EXPENSE"},
        )
        self.assertEqual(res_abs.status_code, 200)
        abs_body = res_abs.json()
        self.assertEqual(abs_body["predicted_category"], "Uncategorized")
        self.assertIsNone(abs_body["backend_category"])
        self.assertEqual(abs_body["prediction_status"], "UNCERTAIN_ABSTAIN")
        self.assertEqual(abs_body["confidence"], 0.28)
        self.assertTrue(abs_body["requires_confirmation"])
        self.assertTrue(abs_body["is_abstained"])

    def test_transaction_type_mismatch_prevents_cross_type_leakage(self) -> None:
        client = self._create_stub_client()

        # Salary predicted cleanly as Income / Salary, but user marked EXPENSE -> abstain safely!
        res = client.post(
            "/api/v1/categorize",
            json={"description": "Monthly Salary", "transaction_type": "EXPENSE"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["predicted_category"], "Uncategorized")
        self.assertIsNone(body["backend_category"])
        self.assertEqual(body["prediction_status"], "UNCERTAIN_ABSTAIN")
        self.assertTrue(body["requires_confirmation"])
        self.assertTrue(body["is_abstained"])
        self.assertFalse(body["type_compatible"])
        self.assertEqual(body["confidence"], 0.93)

    def test_input_validation_errors(self) -> None:
        client = self._create_stub_client(max_batch_size=2)

        # Empty description
        r1 = client.post("/api/v1/categorize", json={"description": ""})
        self.assertEqual(r1.status_code, 422)
        self.assertEqual(r1.json()["error_code"], "VALIDATION_ERROR")

        # Whitespace-only description
        r2 = client.post("/api/v1/categorize", json={"description": "   \t\n  "})
        self.assertEqual(r2.status_code, 422)

        # Unsupported transaction type
        r3 = client.post(
            "/api/v1/categorize",
            json={"description": "Coffee", "transaction_type": "TRANSFER"},
        )
        self.assertEqual(r3.status_code, 422)

        # Missing required description field
        r4 = client.post("/api/v1/categorize", json={"transaction_type": "EXPENSE"})
        self.assertEqual(r4.status_code, 422)

        # Empty batch list rejected cleanly
        r_empty_batch = client.post("/api/v1/categorize/batch", json={"items": []})
        self.assertEqual(r_empty_batch.status_code, 422)

        # Non-string description rejected cleanly
        r_non_str = client.post("/api/v1/categorize", json={"description": 12345})
        self.assertEqual(r_non_str.status_code, 422)

        # Invalid JSON body
        r5 = client.post(
            "/api/v1/categorize",
            content="{not valid json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(r5.status_code, 422)
        self.assertEqual(r5.json()["error_code"], "INVALID_JSON")

        # Description > 500 chars rejected rather than truncated
        r6 = client.post("/api/v1/categorize", json={"description": "x" * 501})
        self.assertEqual(r6.status_code, 422)

        # Extra unexpected field (e.g., attempted path injection)
        r7 = client.post(
            "/api/v1/categorize",
            json={"description": "Coffee", "model_path": "/etc/passwd"},
        )
        self.assertEqual(r7.status_code, 422)

        # Oversized batch
        r8 = client.post(
            "/api/v1/categorize/batch",
            json={
                "items": [
                    {"description": "Cafe 1"},
                    {"description": "Cafe 2"},
                    {"description": "Cafe 3"},
                ]
            },
        )
        self.assertEqual(r8.status_code, 400)
        self.assertEqual(r8.json()["error_code"], "BATCH_SIZE_EXCEEDED")

    def test_batch_ordering_and_safe_item_exception_handling(self) -> None:
        client = self._create_stub_client(max_batch_size=5)

        res = client.post(
            "/api/v1/categorize/batch",
            json={
                "items": [
                    {"description": "  Morning Cafe  ", "transaction_type": "EXPENSE"},
                    {"description": "explode item"},
                    {"description": "Monthly Salary", "transaction_type": "INCOME"},
                ]
            },
        )
        self.assertEqual(res.status_code, 200)
        payload = res.json()
        self.assertEqual(payload["total"], 3)
        results = payload["results"]
        self.assertEqual(len(results), 3)

        # Order & verbatim description preservation
        self.assertEqual(results[0]["description"], "  Morning Cafe  ")
        self.assertEqual(results[0]["predicted_category"], "Dining & Takeout")

        # Individual item exception fails safely without path/trace leakage
        self.assertEqual(results[1]["description"], "explode item")
        self.assertEqual(results[1]["predicted_category"], "Uncategorized")
        self.assertIsNone(results[1]["backend_category"])
        self.assertEqual(results[1]["prediction_status"], "UNCERTAIN_ABSTAIN")
        self.assertTrue(results[1]["is_abstained"])
        self.assertTrue(results[1]["requires_confirmation"])

        self.assertEqual(results[2]["description"], "Monthly Salary")
        self.assertEqual(results[2]["backend_category"], "Salary")
        _assert_no_sensitive_leakage(self, res.text)

    def test_single_prediction_exception_and_timeout_no_leakage(self) -> None:
        err_client = self._create_stub_client(mode="raise")
        r_err = err_client.post("/api/v1/categorize", json={"description": "Cafe"})
        self.assertEqual(r_err.status_code, 500)
        self.assertEqual(r_err.json()["error_code"], "PREDICTION_FAILED")
        _assert_no_sensitive_leakage(self, r_err.text)

        slow_client = self._create_stub_client(mode="slow", timeout_seconds=0.05)
        r_to = slow_client.post("/api/v1/categorize", json={"description": "Cafe"})
        self.assertEqual(r_to.status_code, 504)
        self.assertEqual(r_to.json()["error_code"], "PREDICTION_TIMEOUT")
        _assert_no_sensitive_leakage(self, r_to.text)


if __name__ == "__main__":
    unittest.main()
