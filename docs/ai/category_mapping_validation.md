# Canonical Category Mapping Validation Report (Phase 5.4)

## 1. 10-Class Canonical Taxonomy to Seeded Backend Mapping
All canonical model labels map strictly to existing system categories seeded in `backend/src/main/resources/db/migration/V2__seed_system_categories.sql` (no database migrations or category names altered).

| Canonical Model Class | Seeded Backend Category | Category Type | Resolution Rule | Present in V2 Seed SQL |
| :--- | :--- | :--- | :--- | :---: |
| Dining & Takeout | `Dining & Food` | `EXPENSE` | Normalized name | Yes |
| Entertainment | `Entertainment` | `EXPENSE` | Exact 1:1 | Yes |
| Groceries | `Groceries` | `EXPENSE` | Exact 1:1 | Yes |
| Healthcare | `Healthcare` | `EXPENSE` | Exact 1:1 | Yes |
| Housing & Rent | `Housing & Rent` | `EXPENSE` | Exact 1:1 | Yes |
| Income / Salary | `Salary` | `INCOME` | Normalized name | Yes |
| Other / Miscellaneous | `Other Expense` | `EXPENSE` | Type-partitioned | Yes |
| Other / Miscellaneous | `Other Income` | `INCOME` | Type-partitioned | Yes |
| Shopping & Retail | `Shopping & Retail` | `EXPENSE` | Exact 1:1 | Yes |
| Transportation | `Transportation` | `EXPENSE` | Exact 1:1 | Yes |
| Utilities | `Utilities` | `EXPENSE` | Exact 1:1 | Yes |

## 2. Transaction Type Business-Rule Safeguard
- In `TransactionCategorizer.predict(description, transaction_type=...)` and `resolve_backend_category(...)`:
  - `EXPENSE` transactions predicted as `Income / Salary` are blocked from `HIGH_CONFIDENCE` auto-assignment (`requires_confirmation=True`, explaining the type conflict).
  - `INCOME` transactions predicted as `EXPENSE`-only canonical classes (anything outside `Income / Salary`, `Other / Miscellaneous`, or `Uncategorized`) similarly trigger `requires_confirmation=True` and conflict warning.
  - `Other / Miscellaneous` cleanly resolves to `Other Expense` (`EXPENSE`) or `Other Income` (`INCOME`) based on `transaction_type`.
