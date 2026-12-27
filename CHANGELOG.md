# Changelog

All notable changes to **JURAGAN** are documented in this file.

## [1.0.0] - 2026-12-27 (`update`)

### Stable Release
- Promoted to stable `v1.0.0` release.

## [0.2.0] - 2026-12-24

### Added
- **Inventory Forecasting & ROP/EOQ Engine** (`juragan/inventory.py`):
  - EWMA, SMA, and blended daily sales velocity forecasting with sample demand standard deviation ($\sigma_d$).
  - Statistical Safety Stock ($z \cdot \sigma_d \cdot \sqrt{L}$), Reorder Point (ROP), Days of Supply (DOS), and Economic Order Quantity (EOQ) per SKU/warehouse.
  - Campaign/promo demand surge multiplier (`live_campaign_multiplier`) for Payday, 12.12, and Flash Sale planning.
- **Multi-Brand SKU Alerting & Restock Planner** (`juragan/inventory.py`):
  - Automatic SKU classification into `CRITICAL_STOCKOUT`, `LOW_STOCK`, `HEALTHY`, and `OVERSTOCK_SLOW_MOVER`, plus full **ABC-XYZ** matrix classification.
  - Prioritized Purchase Order (PO) draft generator (`P1_URGENT`, `P2_HIGH`, `P3_NORMAL`) grouped by supplier & warehouse with MOQ rounding, estimated working capital (IDR), and per-brand capital breakdown.
  - Ready-to-send **WhatsApp** (`*bold*`) and **Telegram** (`**bold**`) alert & restock plan formatters.
- **SQLite Persistence & Importers** (`juragan/inventory_db.py`):
  - Persistent SQLite schema (`inventory_skus`, `inventory_sales_history`, `inventory_po_drafts`).
  - CSV & JSON SKU/sales-velocity importers, read-only `toko.db` bridge, and deterministic synthetic Indonesian multi-brand e-commerce SKU catalog (`seed-inventory`).
- **FastAPI REST API** (`juragan/api.py`):
  - Endpoints: `GET /health`, `POST /v1/inventory/seed`, `POST /v1/inventory/import`, `POST /v1/inventory/analyze`, `GET /v1/inventory/alerts`, `GET /v1/inventory/restock-plan`, and `GET /v1/inventory/po-drafts`.
- **CLI Extensions** (`juragan/cli.py`):
  - Added `seed-inventory`, `import-skus`, `analyze`, `alerts`, `restock-plan`, and `serve` subcommands while preserving all existing MCP agent commands (`seed`, `ask`, `mcp`, `eval`).
- **Testing & CI**:
  - Added `tests/test_inventory.py` covering ROP/Safety Stock/EOQ math, campaign surge multiplier, ABC-XYZ classification, multi-brand PO generation, SQLite/CSV/JSON persistence, FastAPI endpoints, and CLI commands.
  - Updated `.github/workflows/ci.yml` to run `ruff check`, `pytest -v`, strict offline evaluation, and inventory CLI smoke tests.

## [0.1.0] - 2026-11-30

### Added
- Initial release of JURAGAN MCP server (`juragan-mcp`), offline/Claude/Ollama data agent, read-only SQL guard + SQLite authorizer, HTML/Chart.js report generator, Google Sheets/CSV import, and 35-task evaluation suite.
