# JURAGAN

**Production-grade Indonesian e-commerce/retail SKU inventory intelligence, ROP/EOQ forecasting, automated restock PO planner, FastAPI REST API, CLI & MCP data agent.**

JURAGAN combines two production layers in one lightweight Python package:

1. **Inventory Intelligence & Automated Restock Engine** (`juragan.inventory`, `juragan.inventory_db`, `juragan.api`, CLI):
   - **Forecasting & ROP/EOQ Engine**: EWMA / SMA / blended daily sales velocity, demand standard deviation ($\sigma_d$), statistical Safety Stock ($z \cdot \sigma_d \cdot \sqrt{L}$), Reorder Point (ROP), Days of Supply (DOS), and Economic Order Quantity (EOQ) per SKU/warehouse.
   - **Campaign Surge Modeling**: `live_campaign_multiplier` for Payday, 12.12, Ramadan, or Flash Sale demand spikes.
   - **Multi-Brand SKU Alerting & ABC-XYZ Matrix**: Classifies every SKU into `CRITICAL_STOCKOUT`, `LOW_STOCK`, `HEALTHY`, and `OVERSTOCK_SLOW_MOVER`, alongside revenue-volatility **ABC-XYZ** tiers (`AX`..`CZ`).
   - **Purchase Order (PO) Restock Planner**: Prioritized PO drafts (`P1_URGENT`, `P2_HIGH`, `P3_NORMAL`) grouped by supplier & warehouse with MOQ rounding, estimated working capital (IDR), per-brand capital breakdown, SQLite persistence, and **WhatsApp** / **Telegram** alert summaries.
   - **FastAPI REST API & CLI**: `/health`, `/v1/inventory/alerts`, `/v1/inventory/restock-plan`, `/v1/inventory/analyze`, `/v1/inventory/import`, `/v1/inventory/seed`, plus `juragan analyze | alerts | restock-plan | import-skus | seed-inventory | serve`.
2. **MCP AI Data Agent** (`juragan-mcp`, `juragan ask`, `juragan eval`):
   - Exposes a shop's SQLite data as 10 MCP tools, 1 resource, and 2 prompts for Claude Desktop, Claude Code, Anthropic SDK, Ollama, or the offline deterministic planner.
   - Read-only safety model with static SQL guard + SQLite authorizer.

```mermaid
flowchart LR
    U["Ops / Merchandising Team"] --> CLI["CLI: analyze | alerts | restock-plan"]
    U --> API["FastAPI REST API<br/>/v1/inventory/*"]
    U --> A["JURAGAN MCP Agent<br/>local | claude | ollama"]
    CLI --> E["InventoryIntelligenceEngine<br/>EWMA/SMA · Safety Stock · ROP · EOQ · ABC-XYZ"]
    API --> E
    E --> IDB[("SQLite inventory.db<br/>CSV / JSON / toko.db bridge")]
    E --> OUT["Prioritized PO Drafts (IDR)<br/>WhatsApp & Telegram Alerts"]
    A -- "MCP (in-process or stdio)" --> S["JURAGAN MCP Server"]
    S --> G{"SQL guard +<br/>SQLite authorizer"}
    G --> M[("In-memory copy<br/>of toko.db")]
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 1. Seed synthetic multi-brand Indonesian retail SKU catalog (16 SKUs, 4 brands, 3 warehouses)
juragan seed-inventory

# 2. Run ROP/EOQ + ABC-XYZ analysis (with 1.8x 12.12 flash-sale surge multiplier)
juragan analyze --campaign-multiplier 1.8

# 3. Generate WhatsApp / Telegram multi-brand alerts
juragan alerts --campaign-multiplier 1.8 --format whatsapp
juragan alerts --brand "Kopi Nusantara Roasters" --format telegram

# 4. Generate prioritized PO drafts with IDR working capital & persist to SQLite
juragan restock-plan --target-days 14 --campaign-multiplier 1.8 --save-po --format whatsapp

# 5. Import your own CSV or JSON SKU catalog / daily sales history
juragan import-skus path/to/skus.csv
juragan analyze --input path/to/skus.json --json

# 6. Start the FastAPI REST API server
juragan serve --host 127.0.0.1 --port 8000 --auto-seed
```

### FastAPI REST API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` | Service status, version, DB path, and loaded SKU count |
| `POST` | `/v1/inventory/seed` | Seed deterministic synthetic multi-brand SKU dataset |
| `POST` | `/v1/inventory/import` | Upsert SKU catalog & daily sales series into SQLite |
| `POST` | `/v1/inventory/analyze` | Full EWMA/SMA velocity, Safety Stock, ROP, DOS, EOQ, and ABC-XYZ analysis |
| `GET` | `/v1/inventory/alerts` | Multi-brand SKU alerts (`brand`, `warehouse`, `status`, `campaign_multiplier`) + WhatsApp/Telegram summaries |
| `GET` | `/v1/inventory/restock-plan` | Prioritized PO drafts grouped by supplier/warehouse with IDR working capital (`save_po=true` persists to SQLite) |
| `GET` | `/v1/inventory/po-drafts` | List persisted PO drafts from SQLite |

### Core Inventory Formulas

- **Daily Velocity ($\hat{d}$)**: EWMA ($\alpha \in (0, 1]$, default `0.3`), SMA, or blended (`0.6 * EWMA + 0.4 * SMA`), scaled by `live_campaign_multiplier`.
- **Safety Stock**: $\text{SS} = z \cdot \sigma_d \cdot \sqrt{L}$ where $z = \Phi^{-1}(\text{service\_level})$ (default 95% $\rightarrow z \approx 1.6449$) and $L$ is supplier lead time in days.
- **Reorder Point (ROP)**: $\text{ROP} = \hat{d} \cdot L + \text{SS}$.
- **Days of Supply (DOS)**: $\text{DOS} = \text{current\_stock} / \hat{d}$.
- **Economic Order Quantity (EOQ)**: $\text{EOQ} = \sqrt{\frac{2 \cdot (365 \cdot \hat{d}) \cdot S}{C \cdot h}}$ where $S$ is ordering cost (IDR), $C$ is unit cost (IDR), and $h$ is annual holding rate.
- **Status Classification**:
  - `CRITICAL_STOCKOUT`: `current_stock == 0` or `DOS < lead_time_days`
  - `LOW_STOCK`: `current_stock <= ROP`
  - `OVERSTOCK_SLOW_MOVER`: `DOS > overstock_days_threshold` (default 60 days) or zero velocity with positive stock
  - `HEALTHY`: all other active SKUs

---

## MCP Agent Quick Start

```bash
juragan seed                                   # builds the synthetic toko.db database
juragan ask "Berapa omzet hari ini?"           # offline planner, no API key needed
juragan ask "Stok apa yang hampir habis?" --transport stdio   # over a real MCP subprocess
juragan ask "Buatkan laporan harian"           # writes reports/laporan-toko-<date>.html
juragan eval --strict                          # offline evaluation (35 tasks), exits 1 on failure
ruff check juragan tests && pytest -v
```

### MCP surface

| Kind | Name | What it does |
|------|------|--------------|
| tool | `get_schema` | Tables, columns, row counts and the data's `as_of` date |
| tool | `run_sql` | One read-only `SELECT`/`WITH` query (guarded, row-limited) |
| tool | `sales_summary` | Revenue, gross profit, margin, transactions, by payment method and category, vs previous period |
| tool | `top_products` | Best sellers by revenue, quantity or profit, optional category filter |
| tool | `stock_status` | Stock, 30-day average daily sales, days of cover, status `habis/kritis/menipis/aman` |
| tool | `restock_plan` | Order list per supplier for N days of stock plus supplier lead time, with cost |
| tool | `sales_trend` | Daily or weekly revenue series, whole shop or one SKU |
| tool | `build_chart` | Chart.js config from labels and values |
| tool | `save_report` | HTML report (simple markdown + charts), written only inside `reports/` |
| tool | `import_sheet` | Load a shared Google Sheet or local CSV as a queryable `sheet_*` table |
| resource | `juragan://schema` | Same as `get_schema` |
| prompt | `laporan_harian`, `rencana_kulakan` | Ready-made daily report and restock-plan requests |

### Safety model (MCP Agent)

- **The database file is never opened for writing.** It is copied into an in-memory SQLite database at start-up. Imported sheets live only in that copy.
- **Two layers on `run_sql`.** A static guard first allows exactly one `SELECT`/`WITH` statement and rejects write/DDL keywords, `PRAGMA`, and `ATTACH`. The query then runs under an SQLite **authorizer** that denies every non-read action.
- **`save_report` cannot escape `reports/`.** Path traversal in titles is neutralised, and HTML is escaped.
- **Destructive and prompt-injection requests are refused.** Covered in the 35-task evaluation suite.

### With Claude or Ollama

```bash
# Claude (Anthropic SDK MCP tool runner)
export ANTHROPIC_API_KEY=...
juragan ask "Bandingkan omzet minggu ini dengan minggu lalu" --provider claude

# Ollama (local, free)
ollama pull qwen2.5:7b
JURAGAN_OLLAMA_MODEL=qwen2.5:7b juragan ask "Produk apa yang paling laku bulan ini?" --provider ollama
```

### Use the MCP server from Claude Desktop / Claude Code

```json
{
  "mcpServers": {
    "juragan": {
      "command": "juragan-mcp",
      "args": ["--db", "/absolute/path/to/data/toko.db", "--reports", "/absolute/path/to/reports"]
    }
  }
}
```

## Project layout

```
juragan/
  __init__.py      package version & exports
  inventory.py     EWMA/SMA velocity, Safety Stock, ROP, DOS, EOQ, ABC-XYZ, PO planner & alert formatters
  inventory_db.py  SQLite persistence, CSV/JSON importers, toko.db bridge & synthetic multi-brand catalog
  api.py           FastAPI REST API (/health, /v1/inventory/*)
  cli.py           juragan seed | ask | mcp | eval | seed-inventory | import-skus | analyze | alerts | restock-plan | serve
  data.py          synthetic toko.db dataset generator
  sqlguard.py      static read-only SQL guard
  store.py         MCP business tools (pure Python, unit-tested)
  mcp_server.py    MCP server: tools, resource, prompts
  agent.py         MCP client + providers (local, claude, ollama) + tool-call tracing
  evaluate.py      35-task evaluation harness with independent ground truth
eval/tasks.json    35 evaluation tasks
tests/
  test_juragan.py    MCP, SQL guard, store tools, agent & evaluation tests
  test_inventory.py  ROP/Safety Stock/EOQ math, campaign surge, ABC-XYZ, PO planner, FastAPI & CLI tests
```

## License

MIT
