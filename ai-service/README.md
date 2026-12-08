# Expense Tracker - FastAPI AI Transaction Categorization Service

Standalone internal Python FastAPI microservice wrapping the calibrated Phase 5.3/5.4 transaction categorization pipeline (`TfidfVectorizer` + group-aware `CalibratedClassifierCV(LogisticRegression)`).

## Implemented Scope (Phase 5.5)
- **Active:** Transaction categorization microservice (`GET /health`, `POST /api/v1/categorize`, `POST /api/v1/categorize/batch`, `/docs`, `/openapi.json`).
- **Out of Scope (Later Phases):** Forecasting, anomaly detection, budget-overrun prediction, financial recommendations, and Spring Boot HTTP client integration.
- **Data Boundary:** The AI service never connects to PostgreSQL, does not persist transactions, and does not train or modify ML artifacts at runtime.

---

## Directory Structure

```text
ai-service/
├── app/
│   ├── main.py                       # FastAPI app factory & lifespan manager
│   ├── config.py                     # Environment-based Pydantic settings
│   ├── schemas/categorization.py     # Strict Pydantic v2 request/response contracts
│   ├── services/
│   │   ├── model_loader.py           # Startup model/metadata validation & loading
│   │   └── categorization_service.py # Prediction delegation, abstention & mapping
│   ├── api/
│   │   ├── dependencies.py           # DI providers for settings, state, service
│   │   └── routes/
│   │       ├── health.py             # GET /health
│   │       └── categorization.py     # POST /api/v1/categorize & /batch
│   └── core/
│       ├── exceptions.py             # Structured sanitized error handlers
│       └── logging_config.py         # Controlled logging without sensitive text
├── models/
│   ├── categorization_pipeline.joblib
│   └── categorization_metadata.json
├── training/                         # Phase 5.3/5.4 preprocessing & inference modules
├── tests/                            # Unit, validation & FastAPI integration suites
├── .env.example
└── requirements.txt
```

---

## Model Artifact Requirements
- `models/categorization_pipeline.joblib` (verified calibrated sklearn `Pipeline` with `tfidf` and `clf` steps)
- `models/categorization_metadata.json` (`selected_model`, `canonical_classes` matching the 10-class taxonomy)
- Startup validation automatically checks artifact existence, pipeline integrity, non-empty vocabulary, canonical class alignment, and JSON metadata integrity via `training.predict_categorization.TransactionCategorizer`.

---

## Setup & Installation

### Windows PowerShell
```powershell
cd ai-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

### Linux / macOS Bash
```bash
cd ai-service
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

---

## Environment Variables (`ai-service/.env.example`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `AI_SERVICE_NAME` | `expense-tracker-ai-service` | Service identifier returned by `/health` |
| `AI_API_VERSION` | `1.0.0` | Exposed API version string |
| `AI_SERVICE_HOST` | `127.0.0.1` | Bind host (`127.0.0.1` local, `0.0.0.0` in private Docker network) |
| `AI_SERVICE_PORT` | `8000` | HTTP port matching Spring Boot `AI_SERVICE_URL` |
| `AI_MODEL_PATH` | `models/categorization_pipeline.joblib` | Pipeline path resolved relative to `ai-service/` |
| `AI_METADATA_PATH` | `models/categorization_metadata.json` | Metadata path resolved relative to `ai-service/` |
| `AI_MAX_BATCH_SIZE` | `50` | Maximum items allowed in `/api/v1/categorize/batch` |
| `AI_MAX_DESCRIPTION_LENGTH` | `500` | Maximum raw description character length (never truncated) |
| `AI_REQUEST_TIMEOUT_SECONDS` | `5.0` | Inference timeout guard per API request |
| `AI_LOG_LEVEL` | `INFO` | Python log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `AI_FAIL_FAST_ON_STARTUP` | `true` | Raise startup error if model/metadata fail validation |

---

## Running Locally

### Windows PowerShell
```powershell
cd ai-service
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Linux / macOS Bash
```bash
cd ai-service
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- **Health Check:** `http://127.0.0.1:8000/health`
- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **OpenAPI JSON:** `http://127.0.0.1:8000/openapi.json`

---

## API Examples

### Single Categorization (`POST /api/v1/categorize`)
**PowerShell:**
```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/categorize" `
  -ContentType "application/json" `
  -Body '{"description": "Netflix monthly subscription", "transaction_type": "EXPENSE"}'
```

**curl:**
```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/categorize \
  -H "Content-Type: application/json" \
  -d '{"description": "Netflix monthly subscription", "transaction_type": "EXPENSE"}'
```

### Batch Categorization (`POST /api/v1/categorize/batch`)
```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/categorize/batch \
  -H "Content-Type: application/json" \
  -d '{
    "items": [
      {"description": "1kg atta and vegetables grocery", "transaction_type": "EXPENSE"},
      {"description": "Masala dosa filter coffee breakfast"}
    ]
  }'
```

---

## Running Automated Tests

From the repository root:
```powershell
ai-service\.venv\Scripts\python.exe -m unittest discover -s ai-service/tests -v
```

Or on Linux/macOS:
```bash
ai-service/.venv/bin/python -m unittest discover -s ai-service/tests -v
```

---

## Internal Deployment & Known Limitations
- **Internal Network Only:** The AI service contains no end-user authentication or CORS wildcard rules and must only be bound to loopback or a private backend Docker/VPC network callable by Spring Boot (`AI_SERVICE_URL`).
- **Model Scope:** Trained on English/Indian daily transaction terminology (2,288 clean records across 1,216 unique normalized descriptions). Out-of-vocabulary or cross-type conflicting inputs safely abstain (`Uncategorized`, `UNCERTAIN_ABSTAIN`, `requires_confirmation=true`).
