# FastAPI AI Service Architecture (Phase 5.5)

## 1. Overview
The **Expense Tracker AI Service** (`ai-service/app`) is a standalone Python FastAPI microservice responsible strictly for ML-based transaction categorization. It exposes internal REST endpoints consumed only by the Spring Boot backend (`http://localhost:8000` locally or internal container DNS in Docker) and reuses the finalized Phase 5.3/5.4 artifact (`LogisticRegression_Calibrated`) without retraining or modifying model weights.

---

## 2. Module Layout & Responsibilities

| Layer | File(s) | Responsibility |
| :--- | :--- | :--- |
| **Application & Lifespan** | `ai-service/app/main.py` | Creates FastAPI app, registers global sanitized exception handlers, runs async `lifespan` startup/shutdown to load the model once and clear state cleanly on shutdown. |
| **Configuration** | `ai-service/app/config.py` | Loads environment variables via Pydantic `BaseSettings`, resolves artifact paths safely relative to `ai-service/`, enforces batch/description/timeout bounds. |
| **Model Lifecycle** | `ai-service/app/services/model_loader.py` | Invokes `TransactionCategorizer(model_path, metadata_path)` once at startup, capturing validated model readiness in `ModelRuntimeState` without leaking local paths on error. |
| **Business Service** | `ai-service/app/services/categorization_service.py` | Delegates prediction and SQL category mapping to Phase 5.4 `predict_with_backend_mapping()`, enforces `EXPENSE`/`INCOME` semantic guardrails, prevents cross-type leakage, preserves batch order, and handles per-item failures safely. |
| **Schemas** | `ai-service/app/schemas/categorization.py` | Strict Pydantic v2 `ConfigDict(extra="forbid")` models for health, single, batch, and error contracts (`TransactionType`, `PredictionStatus`). |
| **API Routes & DI** | `ai-service/app/api/dependencies.py`, `routes/health.py`, `routes/categorization.py` | Injects runtime settings/model state, checks `GET /health`, enforces `ai_request_timeout_seconds` around threadpool inference on `/api/v1/categorize` and `/api/v1/categorize/batch`. |
| **Core Hardening** | `ai-service/app/core/exceptions.py`, `core/logging_config.py` | Structured error taxonomy (`400`, `422`, `500`, `503`, `504`) guaranteed free of tracebacks or absolute filesystem paths; diagnostic logging omits raw sensitive descriptions. |

---

## 3. Lifespan, Thread-Safety & Determinism
1. **Single Load at Startup:** FastAPI `lifespan` invokes `load_model_state(settings)` once during startup and stores `ModelRuntimeState` on `app.state.model_state`. Requests never reload `categorization_pipeline.joblib` per request.
2. **Fail-Clear Startup vs. Readiness Probe:** When `AI_FAIL_FAST_ON_STARTUP=true` (default), missing/corrupted/incompatible artifacts immediately fail startup with `ModelArtifactFailureError`. When disabled (or prior to readiness), `GET /health` returns HTTP `503` (`status="unavailable"`, `model_ready=false`) and categorization endpoints return HTTP `503` (`MODEL_NOT_READY`).
3. **Concurrent Read-Only Inference:** Loaded `TfidfVectorizer` + calibrated `LogisticRegression` estimator attributes remain immutable during inference. Async route handlers offload synchronous prediction calls via FastAPI `run_in_threadpool` wrapped with `asyncio.wait_for(..., timeout=ai_request_timeout_seconds)`.
4. **Reuse Over Duplication:** Normalization (`normalize_description`), canonical taxonomy verification (`CANONICAL_CATEGORIES`, `CANONICAL_TO_BACKEND_MAP`, `resolve_backend_category`), probability simplex checks, and threshold logic (`0.65` / `0.40`) all execute directly inside Phase 5.4 `TransactionCategorizer`.

---

## 4. Security & Deployment Boundaries
- **Internal Service Only:** No user JWT authentication exists inside `ai-service`, and no CORS wildcard headers are added. Only Spring Boot should reach ports exposed by Uvicorn inside the trusted private network.
- **No Database Connectivity:** `ai-service` does not connect to PostgreSQL, does not persist transactions, and does not perform authorization or ownership checks.
- **Input & Execution Hardening:** Strict schema validation (`extra="forbid"`) rejects unknown fields (`model_path`, etc.), oversized batches (`> ai_max_batch_size`), whitespace descriptions, and descriptions exceeding `ai_max_description_length` without silent truncation or shell invocation.
- **Error Sanitization:** Custom exception handlers suppress Python tracebacks, exception file paths, and internal environment values from all API responses.
