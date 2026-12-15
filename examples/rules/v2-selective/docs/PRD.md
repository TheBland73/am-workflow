# PRD · 订单幂等性 EARS 需求规格

### REQ-01 订单创建幂等键约束

When a client submits an order request with `idempotency_key`, the service SHALL persist the key atomically within `50` ms and return a deterministic HTTP status (`200` on replay, `409` on payload mismatch).

- **Normal Scenario**: GIVEN a fresh `idempotency_key`, WHEN `POST /orders` is invoked, THEN the stock decreases once and status `201` is returned.
- **Exception Scenario**: GIVEN an already committed `idempotency_key` with a different SKU payload, WHEN `POST /orders` is invoked, THEN no stock changes and status `409` is returned.
