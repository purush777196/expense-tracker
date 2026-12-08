# FastAPI AI Categorization Service – Spring Boot Integration Contract

This specification defines the internal HTTP+JSON integration contract between the **Spring Boot backend** (`backend/`) and the **FastAPI AI service** (`ai-service/`). Actual Spring Boot client implementation belongs in the subsequent integration phase.

---

## 1. Service Ownership Boundary

| Concern | Spring Boot Backend | FastAPI AI Service |
| :--- | :--- | :--- |
| Authentication & JWT Validation | **Yes** | No (internal network only) |
| Transaction Persistence & Ownership | **Yes** (PostgreSQL) | No database access |
| Financial Amount / Date Validation | **Yes** | No |
| ML Inference & Calibration Scoring | No | **Yes** (`TfidfVectorizer` + calibrated `LogisticRegression`) |
| Canonical-to-SQL Category Name Mapping | Lookup / final save | **Yes** (`resolve_backend_category`) |
| Final User Confirmation & Override | **Yes** (`aiCategorized` flag) | Advisory (`requires_confirmation`, `is_abstained`) |

---

## 2. Backend Configuration Reference
Matches `backend/src/main/resources/application.yml` (`app.ai-service.*`):

```yaml
app:
  ai-service:
    url: ${AI_SERVICE_URL:http://localhost:8000}
    connect-timeout-ms: 1500
    read-timeout-ms: 2000
```

- **Local default base URL:** `http://127.0.0.1:8000` (or `http://localhost:8000`)
- **Docker internal network example:** `http://ai-service:8000`
- **Recommended client timeouts:** `connect-timeout-ms: 1500`, `read-timeout-ms: 2000` for single predictions (slightly higher if sending 50-item batches, up to AI service `AI_REQUEST_TIMEOUT_SECONDS=5.0`).

---

## 3. Endpoints

### 3.1 `GET /health`
Verifies service liveness and loaded model readiness before or alongside traffic checks.

- **200 OK (Ready):**
```json
{
  "status": "healthy",
  "service": "expense-tracker-ai-service",
  "model_loaded": true,
  "model_ready": true,
  "api_version": "1.0.0",
  "model_name": "LogisticRegression_Calibrated"
}
```
- **503 Service Unavailable (Not Ready):**
```json
{
  "status": "unavailable",
  "service": "expense-tracker-ai-service",
  "model_loaded": false,
  "model_ready": false,
  "api_version": "1.0.0",
  "model_name": null
}
```

### 3.2 `POST /api/v1/categorize`
Categorizes one transaction description with optional `transaction_type` (`"EXPENSE"` or `"INCOME"`).

#### Request Body
```json
{
  "description": "Netflix monthly subscription",
  "transaction_type": "EXPENSE"
}
```
- `description`: Required `string`, non-whitespace, `1..500` chars (Spring Boot `CreateTransactionRequest` allows `2..255`).
- `transaction_type`: Optional `"EXPENSE"` | `"INCOME"`. When omitted, canonical type compatibility defaults cleanly to the canonical class's primary type; when provided, cross-type predictions abstain safely.

#### Response `200 OK` (High Confidence Example)
```json
{
  "description": "Netflix monthly subscription",
  "predicted_category": "Entertainment",
  "backend_category": "Entertainment",
  "confidence": 0.9441,
  "prediction_status": "HIGH_CONFIDENCE",
  "requires_confirmation": false,
  "is_abstained": false,
  "type_compatible": true,
  "top_candidates": [
    {
      "category": "Entertainment",
      "probability": 0.9441,
      "decision_score": null
    },
    {
      "category": "Other / Miscellaneous",
      "probability": 0.0163,
      "decision_score": null
    }
  ],
  "reason": "Top probability (94.41%) meets high-confidence threshold (65%)."
}
```

#### Response `200 OK` (Abstention Example)
```json
{
  "description": "Zylker QuantumMart XYZ987",
  "predicted_category": "Uncategorized",
  "backend_category": null,
  "confidence": 0.0,
  "prediction_status": "UNCERTAIN_ABSTAIN",
  "requires_confirmation": true,
  "is_abstained": true,
  "type_compatible": false,
  "top_candidates": [],
  "reason": "No recognizable vocabulary tokens matched in TF-IDF index (OOV description)."
}
```

### 3.3 `POST /api/v1/categorize/batch`
Categorizes an ordered list of up to `AI_MAX_BATCH_SIZE` (default `50`) transaction requests.

#### Request Body
```json
{
  "items": [
    {
      "description": "1kg atta and vegetables grocery",
      "transaction_type": "EXPENSE"
    },
    {
      "description": "Masala dosa filter coffee breakfast"
    }
  ]
}
```

#### Response `200 OK`
```json
{
  "total": 2,
  "results": [
    {
      "description": "1kg atta and vegetables grocery",
      "predicted_category": "Groceries",
      "backend_category": "Groceries",
      "confidence": 0.9134,
      "prediction_status": "HIGH_CONFIDENCE",
      "requires_confirmation": false,
      "is_abstained": false,
      "type_compatible": true,
      "top_candidates": [
        {"category": "Groceries", "probability": 0.9134, "decision_score": null},
        {"category": "Other / Miscellaneous", "probability": 0.0447, "decision_score": null}
      ],
      "reason": "Top probability (91.34%) meets high-confidence threshold (65%)."
    },
    {
      "description": "Masala dosa filter coffee breakfast",
      "predicted_category": "Dining & Takeout",
      "backend_category": "Dining & Food",
      "confidence": 0.8548,
      "prediction_status": "HIGH_CONFIDENCE",
      "requires_confirmation": false,
      "is_abstained": false,
      "type_compatible": true,
      "top_candidates": [
        {"category": "Dining & Takeout", "probability": 0.8548, "decision_score": null},
        {"category": "Groceries", "probability": 0.0685, "decision_score": null},
        {"category": "Other / Miscellaneous", "probability": 0.0598, "decision_score": null}
      ],
      "reason": "Top probability (85.48%) meets high-confidence threshold (65%)."
    }
  ]
}
```

---

## 4. HTTP Status Codes & Error Contract

| HTTP Status | `error_code` | Meaning | Spring Boot Handling |
| :--- | :--- | :--- | :--- |
| `200` | — | Successful prediction / batch response | Inspect `prediction_status`, `is_abstained`, `requires_confirmation` |
| `400` | `BATCH_SIZE_EXCEEDED` | Batch item count exceeds `AI_MAX_BATCH_SIZE` | Chunk batches into <= 50 items before sending |
| `422` | `VALIDATION_ERROR` / `INVALID_JSON` | Empty/whitespace description, unknown `transaction_type`, malformed JSON, > 500 chars | Validate DTO upfront; never forward blank text |
| `500` | `PREDICTION_FAILED` / `INTERNAL_SERVER_ERROR` | Runtime inference or internal error | Fail open to manual category selection |
| `503` | `MODEL_NOT_READY` / `MODEL_ARTIFACT_FAILURE` | Model not loaded or unavailable | Fail open; prompt user to pick category manually |
| `504` | `PREDICTION_TIMEOUT` | Inference exceeded `AI_REQUEST_TIMEOUT_SECONDS` | Fall back gracefully without blocking transaction save |

---

## 5. Confidence, Abstention & Type Mismatch Semantics
1. **`HIGH_CONFIDENCE` (`confidence >= 0.65`, `requires_confirmation=false`, `is_abstained=false`):** Spring Boot may pre-select the matching seeded `Category` entity (`backend_category` + `transaction_type`), keeping final confirmation/edit available to the user.
2. **`REQUIRES_CONFIRMATION` (`0.40 <= confidence < 0.65`, `requires_confirmation=true`, `is_abstained=false`):** UI should present `backend_category` and `top_candidates` for explicit user confirmation rather than auto-committing.
3. **`UNCERTAIN_ABSTAIN` (`confidence < 0.40`, OOV, or type conflict; `predicted_category="Uncategorized"`, `backend_category=null`, `requires_confirmation=true`, `is_abstained=true`):** Do not auto-assign any category; require manual category selection.
4. **Transaction-Type Guardrail:** If the predicted canonical class conflicts with `transaction_type` (e.g., an `INCOME` transaction matching `Entertainment`, or an `EXPENSE` transaction matching `Income / Salary`), the AI service sets `is_abstained=true`, `predicted_category="Uncategorized"`, `backend_category=null`, `type_compatible=false`, and filters conflicting candidates from `top_candidates`.

---

## 6. Canonical-to-Backend Category Mapping
From Phase 5.4 (`training.preprocessing.CANONICAL_TO_BACKEND_MAP`) aligned with `backend/src/main/resources/db/migration/V2__seed_system_categories.sql`:

| Canonical ML Class | `EXPENSE` Backend Category | `INCOME` Backend Category |
| :--- | :--- | :--- |
| `Housing & Rent` | `Housing & Rent` | *Abstains (conflict)* |
| `Groceries` | `Groceries` | *Abstains (conflict)* |
| `Dining & Takeout` | `Dining & Food` | *Abstains (conflict)* |
| `Utilities` | `Utilities` | *Abstains (conflict)* |
| `Transportation` | `Transportation` | *Abstains (conflict)* |
| `Healthcare` | `Healthcare` | *Abstains (conflict)* |
| `Entertainment` | `Entertainment` | *Abstains (conflict)* |
| `Shopping & Retail` | `Shopping & Retail` | *Abstains (conflict)* |
| `Income / Salary` | *Abstains (conflict)* | `Salary` |
| `Other / Miscellaneous` | `Other Expense` | `Other Income` |

---

## 7. Retry Policy & Service-Unavailable Behavior
- **Fail-Open Financial Core:** Transaction creation/editing in Spring Boot must **never** fail solely because the AI service is offline, slow, or returns `503`/`504`/`500`. When unavailable, Spring Boot falls back cleanly so the user selects `categoryId` directly (`aiCategorized=false`).
- **Retries:** Because categorization requests are pure, side-effect-free reads, Spring Boot may perform **at most 1 quick retry** (`50-100ms` backoff) only on transient connect timeouts or HTTP `503`/`504`. Never retry on `400` or `422` validation errors, and stay within overall synchronous request budgets (`<= 2s`).
