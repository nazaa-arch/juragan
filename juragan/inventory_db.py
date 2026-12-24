"""SQLite persistence, CSV/JSON SKU & sales-velocity importer, toko.db bridge,
and synthetic Indonesian multi-brand e-commerce/retail SKU dataset generator.
"""

from __future__ import annotations

import csv
import json
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from .inventory import SKUInput

INVENTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory_skus (
    sku TEXT NOT NULL,
    warehouse TEXT NOT NULL DEFAULT 'MAIN',
    name TEXT NOT NULL,
    brand TEXT NOT NULL DEFAULT 'General',
    category TEXT NOT NULL DEFAULT 'General',
    supplier TEXT NOT NULL DEFAULT 'Default Supplier',
    unit TEXT NOT NULL DEFAULT 'pcs',
    current_stock INTEGER NOT NULL,
    cost_price_idr REAL NOT NULL,
    sell_price_idr REAL NOT NULL,
    lead_time_days REAL NOT NULL DEFAULT 3.0,
    moq INTEGER NOT NULL DEFAULT 1,
    avg_daily_sales REAL,
    demand_std_dev REAL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (sku, warehouse)
);

CREATE TABLE IF NOT EXISTS inventory_sales_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL,
    warehouse TEXT NOT NULL DEFAULT 'MAIN',
    sold_at TEXT NOT NULL,
    qty REAL NOT NULL,
    UNIQUE (sku, warehouse, sold_at)
);

CREATE TABLE IF NOT EXISTS inventory_po_drafts (
    po_number TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    supplier TEXT NOT NULL,
    warehouse TEXT NOT NULL,
    priority TEXT NOT NULL,
    campaign_multiplier REAL NOT NULL,
    total_capital_idr REAL NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inv_sales_sku_wh ON inventory_sales_history(sku, warehouse, sold_at);
"""

# Synthetic Indonesian multi-brand e-commerce / retail SKU catalog (100% synthetic & generic)
# (sku, name, brand, warehouse, category, supplier, unit, cost, sell, lead_time, moq, base_vel, volatility, cover_mode)
DEMO_ECOMMERCE_SKUS: list[tuple[Any, ...]] = [
    ("NSN-BRS-5K", "Beras Pandan Wangi 5 kg", "Nusantara Essentials", "WH-JKT", "Sembako", "PT Pangan Nusantara", "karung", 68000, 79000, 3, 5, 22.0, 0.20, "critical"),
    ("NSN-MNY-2L", "Minyak Goreng Premium 2 L", "Nusantara Essentials", "WH-JKT", "Sembako", "PT Pangan Nusantara", "pouch", 31000, 36500, 3, 6, 30.0, 0.25, "low"),
    ("NSN-GLA-1K", "Gula Kristal Putih 1 kg", "Nusantara Essentials", "WH-SBY", "Sembako", "CV Sumber Pangan", "pack", 15500, 18500, 4, 10, 18.0, 0.30, "healthy"),
    ("NSN-TPG-1K", "Tepung Terigu Protein Sedang 1 kg", "Nusantara Essentials", "WH-BDG", "Sembako", "PT Pangan Nusantara", "pack", 11000, 13500, 3, 10, 4.0, 0.80, "overstock"),
    ("KNR-ARB-250", "Kopi Arabika Gayo Roast 250 g", "Kopi Nusantara Roasters", "WH-JKT", "Minuman", "CV Roastery Nusantara", "bag", 48000, 78000, 5, 10, 16.0, 0.35, "critical"),
    ("KNR-RBS-500", "Kopi Robusta Lampung 500 g", "Kopi Nusantara Roasters", "WH-SBY", "Minuman", "CV Roastery Nusantara", "bag", 42000, 65000, 5, 10, 12.0, 0.40, "low"),
    ("KNR-DRP-10", "Kopi Drip Bag Assorted 10s", "Kopi Nusantara Roasters", "WH-JKT", "Minuman", "CV Roastery Nusantara", "box", 35000, 58000, 4, 5, 9.0, 0.65, "healthy"),
    ("KNR-MTC-100", "Matcha Latte Powder 100 g", "Kopi Nusantara Roasters", "WH-BDG", "Minuman", "CV Roastery Nusantara", "tin", 38000, 62000, 6, 6, 1.2, 1.20, "overstock"),
    ("DPB-KCP-500", "Kecap Manis Organik 500 ml", "Dapur Bunda", "WH-JKT", "Bumbu", "UD Bumbu Sejahtera", "botol", 16000, 23000, 2, 12, 25.0, 0.22, "low"),
    ("DPB-SML-200", "Sambal Bawang Rumahan 200 g", "Dapur Bunda", "WH-SBY", "Bumbu", "UD Bumbu Sejahtera", "jar", 18000, 28000, 3, 12, 20.0, 0.55, "critical"),
    ("DPB-RND-100", "Bumbu Rendang Padang Instan 100 g", "Dapur Bunda", "WH-JKT", "Bumbu", "UD Bumbu Sejahtera", "pouch", 9500, 15500, 2, 20, 14.0, 0.45, "healthy"),
    ("DPB-KLD-250", "Kaldu Jamur Non-MSG 250 g", "Dapur Bunda", "WH-BDG", "Bumbu", "UD Bumbu Sejahtera", "pouch", 21000, 32000, 4, 10, 0.8, 1.35, "overstock"),
    ("SHA-MDU-500", "Madu Hutan Murni 500 ml", "Sehat Alami", "WH-JKT", "Kesehatan", "PT Herbal Jaya", "botol", 62000, 98000, 4, 6, 11.0, 0.30, "low"),
    ("SHA-JHE-200", "Jahe Merah Instan 200 g", "Sehat Alami", "WH-SBY", "Kesehatan", "PT Herbal Jaya", "jar", 24000, 39000, 4, 12, 15.0, 0.60, "critical"),
    ("SHA-OAT-800", "Rolled Oats Organik 800 g", "Sehat Alami", "WH-JKT", "Kesehatan", "PT Herbal Jaya", "pouch", 32000, 49000, 3, 8, 10.0, 0.28, "healthy"),
    ("SHA-CHI-250", "Chia Seed Premium 250 g", "Sehat Alami", "WH-BDG", "Kesehatan", "PT Herbal Jaya", "pouch", 28000, 44000, 5, 10, 0.0, 0.00, "overstock"),
]


def _parse_float_series(raw: Any) -> tuple[float, ...]:
    if raw is None or raw == "":
        return ()
    if isinstance(raw, (list, tuple)):
        return tuple(max(0.0, float(x)) for x in raw)
    text = str(raw).strip()
    if not text:
        return ()
    if text.startswith("["):
        arr = json.loads(text)
        return tuple(max(0.0, float(x)) for x in arr)
    sep = ";" if ";" in text else ("|" if "|" in text else ",")
    return tuple(max(0.0, float(tok.strip())) for tok in text.split(sep) if tok.strip())


def _opt_float(val: Any) -> float | None:
    if val is None or str(val).strip() == "":
        return None
    return float(val)


class InventoryRepository:
    """SQLite persistence layer for multi-brand SKU inventory, sales history, and PO drafts."""

    def __init__(self, db_path: str | Path = "data/inventory.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    def init_schema(self) -> None:
        with self._connect() as con:
            con.executescript(INVENTORY_SCHEMA)

    def sku_count(self) -> int:
        with self._connect() as con:
            return int(con.execute("SELECT COUNT(*) FROM inventory_skus").fetchone()[0])

    def upsert_skus(self, skus: Sequence[SKUInput], as_of: date | None = None) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        end_date = as_of or date.today()
        with self._connect() as con:
            for item in skus:
                con.execute(
                    """INSERT INTO inventory_skus
                       (sku, warehouse, name, brand, category, supplier, unit,
                        current_stock, cost_price_idr, sell_price_idr, lead_time_days,
                        moq, avg_daily_sales, demand_std_dev, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(sku, warehouse) DO UPDATE SET
                        name=excluded.name,
                        brand=excluded.brand,
                        category=excluded.category,
                        supplier=excluded.supplier,
                        unit=excluded.unit,
                        current_stock=excluded.current_stock,
                        cost_price_idr=excluded.cost_price_idr,
                        sell_price_idr=excluded.sell_price_idr,
                        lead_time_days=excluded.lead_time_days,
                        moq=excluded.moq,
                        avg_daily_sales=excluded.avg_daily_sales,
                        demand_std_dev=excluded.demand_std_dev,
                        updated_at=excluded.updated_at""",
                    (
                        item.sku,
                        item.warehouse,
                        item.name,
                        item.brand,
                        item.category,
                        item.supplier,
                        item.unit,
                        int(item.current_stock),
                        float(item.cost_price_idr),
                        float(item.sell_price_idr),
                        float(item.lead_time_days),
                        int(item.moq),
                        item.avg_daily_sales,
                        item.demand_std_dev,
                        now_iso,
                    ),
                )
                if item.daily_sales:
                    con.execute(
                        "DELETE FROM inventory_sales_history WHERE sku = ? AND warehouse = ?",
                        (item.sku, item.warehouse),
                    )
                    n = len(item.daily_sales)
                    start = end_date - timedelta(days=n - 1)
                    rows = [
                        (item.sku, item.warehouse, (start + timedelta(days=i)).isoformat(), float(q))
                        for i, q in enumerate(item.daily_sales)
                    ]
                    con.executemany(
                        """INSERT INTO inventory_sales_history (sku, warehouse, sold_at, qty)
                           VALUES (?, ?, ?, ?)""",
                        rows,
                    )
            con.commit()
        return len(skus)

    def load_skus(self, brand: str | None = None, warehouse: str | None = None) -> list[SKUInput]:
        clauses: list[str] = []
        params: list[Any] = []
        if brand:
            clauses.append("LOWER(brand) = LOWER(?)")
            params.append(brand.strip())
        if warehouse:
            clauses.append("LOWER(warehouse) = LOWER(?)")
            params.append(warehouse.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as con:
            sku_rows = con.execute(
                f"SELECT * FROM inventory_skus {where} ORDER BY brand, warehouse, sku",
                tuple(params),
            ).fetchall()
            out: list[SKUInput] = []
            for r in sku_rows:
                hist = con.execute(
                    """SELECT qty FROM inventory_sales_history
                       WHERE sku = ? AND warehouse = ?
                       ORDER BY sold_at ASC""",
                    (r["sku"], r["warehouse"]),
                ).fetchall()
                daily = tuple(float(h["qty"]) for h in hist)
                out.append(
                    SKUInput(
                        sku=r["sku"],
                        name=r["name"],
                        brand=r["brand"],
                        warehouse=r["warehouse"],
                        category=r["category"],
                        supplier=r["supplier"],
                        unit=r["unit"],
                        current_stock=int(r["current_stock"]),
                        cost_price_idr=float(r["cost_price_idr"]),
                        sell_price_idr=float(r["sell_price_idr"]),
                        lead_time_days=float(r["lead_time_days"]),
                        moq=int(r["moq"]),
                        daily_sales=daily,
                        avg_daily_sales=r["avg_daily_sales"],
                        demand_std_dev=r["demand_std_dev"],
                    )
                )
        return out

    def import_csv(self, path: str | Path, as_of: date | None = None) -> dict[str, Any]:
        """Import SKU & sales-velocity CSV into SQLite.

        Supports either:
        - SKU catalog CSV (columns: sku, name, current_stock, cost_price_idr, sell_price_idr,
          optional brand, warehouse, category, supplier, unit, lead_time_days, moq,
          daily_sales (semicolon/pipe-separated), avg_daily_sales, demand_std_dev)
        - Daily sales history CSV (columns: sku, sold_at, qty, optional warehouse)
        """
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"CSV file not found: {p}")
        with p.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise ValueError("CSV file has no header row")
            fields = {c.strip().lower() for c in reader.fieldnames}
            rows = [{k.strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in r.items()} for r in reader]

        if {"sku", "sold_at", "qty"} <= fields and "current_stock" not in fields:
            with self._connect() as con:
                for r in rows:
                    con.execute(
                        """INSERT INTO inventory_sales_history (sku, warehouse, sold_at, qty)
                           VALUES (?, ?, ?, ?)
                           ON CONFLICT(sku, warehouse, sold_at) DO UPDATE SET qty=excluded.qty""",
                        (r["sku"], r.get("warehouse") or "MAIN", r["sold_at"], float(r["qty"])),
                    )
                con.commit()
            return {"mode": "sales_history", "rows_imported": len(rows)}

        skus: list[SKUInput] = []
        for r in rows:
            if not r.get("sku"):
                continue
            skus.append(
                SKUInput(
                    sku=r["sku"],
                    name=r.get("name") or r["sku"],
                    brand=r.get("brand") or "General",
                    warehouse=r.get("warehouse") or "MAIN",
                    category=r.get("category") or "General",
                    supplier=r.get("supplier") or "Default Supplier",
                    unit=r.get("unit") or "pcs",
                    current_stock=int(float(r.get("current_stock") or 0)),
                    cost_price_idr=float(r.get("cost_price_idr") or r.get("cost_price") or 0),
                    sell_price_idr=float(r.get("sell_price_idr") or r.get("sell_price") or 0),
                    lead_time_days=float(r.get("lead_time_days") or 3.0),
                    moq=int(float(r.get("moq") or 1)),
                    daily_sales=_parse_float_series(r.get("daily_sales")),
                    avg_daily_sales=_opt_float(r.get("avg_daily_sales")),
                    demand_std_dev=_opt_float(r.get("demand_std_dev")),
                )
            )
        count = self.upsert_skus(skus, as_of=as_of)
        return {"mode": "skus", "rows_imported": count}

    def import_json(self, source: str | Path | list[dict[str, Any]] | dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
        """Import SKU & sales-velocity JSON file or parsed object into SQLite."""
        if isinstance(source, (str, Path)):
            p = Path(source)
            if not p.is_file():
                raise FileNotFoundError(f"JSON file not found: {p}")
            data = json.loads(p.read_text(encoding="utf-8"))
        else:
            data = source

        records = data.get("skus", []) if isinstance(data, dict) else data
        if not isinstance(records, list):
            raise ValueError("JSON must be a list of SKU objects or {'skus': [...]}")

        skus: list[SKUInput] = []
        for r in records:
            skus.append(
                SKUInput(
                    sku=str(r["sku"]),
                    name=str(r.get("name") or r["sku"]),
                    brand=str(r.get("brand") or "General"),
                    warehouse=str(r.get("warehouse") or "MAIN"),
                    category=str(r.get("category") or "General"),
                    supplier=str(r.get("supplier") or "Default Supplier"),
                    unit=str(r.get("unit") or "pcs"),
                    current_stock=int(r.get("current_stock", 0)),
                    cost_price_idr=float(r.get("cost_price_idr", r.get("cost_price", 0))),
                    sell_price_idr=float(r.get("sell_price_idr", r.get("sell_price", 0))),
                    lead_time_days=float(r.get("lead_time_days", 3.0)),
                    moq=int(r.get("moq", 1)),
                    daily_sales=_parse_float_series(r.get("daily_sales")),
                    avg_daily_sales=_opt_float(r.get("avg_daily_sales")),
                    demand_std_dev=_opt_float(r.get("demand_std_dev")),
                )
            )
        count = self.upsert_skus(skus, as_of=as_of)
        return {"mode": "skus", "rows_imported": count}

    def save_po_drafts(self, restock_plan: dict[str, Any]) -> int:
        """Persist generated Purchase Order drafts to SQLite."""
        now_iso = datetime.now(timezone.utc).isoformat()
        drafts = restock_plan.get("purchase_orders", [])
        mult = float(restock_plan.get("campaign_multiplier", 1.0))
        with self._connect() as con:
            for d in drafts:
                con.execute(
                    """INSERT INTO inventory_po_drafts
                       (po_number, created_at, supplier, warehouse, priority,
                        campaign_multiplier, total_capital_idr, payload_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(po_number) DO UPDATE SET
                        created_at=excluded.created_at,
                        supplier=excluded.supplier,
                        warehouse=excluded.warehouse,
                        priority=excluded.priority,
                        campaign_multiplier=excluded.campaign_multiplier,
                        total_capital_idr=excluded.total_capital_idr,
                        payload_json=excluded.payload_json""",
                    (
                        d["po_number"],
                        now_iso,
                        d["supplier"],
                        d["warehouse"],
                        d["priority"],
                        mult,
                        float(d["estimated_working_capital_idr"]),
                        json.dumps(d, ensure_ascii=False),
                    ),
                )
            con.commit()
        return len(drafts)

    def list_po_drafts(self) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT payload_json, created_at FROM inventory_po_drafts ORDER BY po_number ASC"
            ).fetchall()
        out = []
        for r in rows:
            item = json.loads(r["payload_json"])
            item["saved_at"] = r["created_at"]
            out.append(item)
        return out

    def seed_demo_inventory(self, seed: int = 20261212, days: int = 30, as_of: date | None = None) -> dict[str, Any]:
        """Seed deterministic synthetic Indonesian multi-brand e-commerce SKU inventory."""
        rng = random.Random(seed)
        end_date = as_of or date(2026, 11, 22)
        skus: list[SKUInput] = []
        for row in DEMO_ECOMMERCE_SKUS:
            sku, name, brand, wh, cat, sup, unit, cost, sell, lt, moq, base_vel, vol, mode = row
            series: list[float] = []
            for d in range(days):
                if base_vel <= 0:
                    series.append(0.0)
                    continue
                day = end_date - timedelta(days=days - 1 - d)
                payday = 1.25 if day.day in (25, 26, 27, 28, 1, 2) else 1.0
                val = max(0.0, round(rng.gauss(base_vel * payday, max(0.1, base_vel * vol)), 1))
                series.append(val)

            avg_v = (sum(series) / len(series)) if series else 0.0
            if mode == "critical":
                stock = max(0, int(round(avg_v * max(0.4, lt * 0.45))))
            elif mode == "low":
                stock = max(1, int(round(avg_v * (lt + 0.3))))
            elif mode == "overstock":
                stock = max(25, int(round(max(avg_v, 1.0) * 95)))
            else:
                stock = max(5, int(round(avg_v * (lt + 16))))

            skus.append(
                SKUInput(
                    sku=sku,
                    name=name,
                    brand=brand,
                    warehouse=wh,
                    category=cat,
                    supplier=sup,
                    unit=unit,
                    current_stock=stock,
                    cost_price_idr=float(cost),
                    sell_price_idr=float(sell),
                    lead_time_days=float(lt),
                    moq=int(moq),
                    daily_sales=tuple(series),
                )
            )
        count = self.upsert_skus(skus, as_of=end_date)
        return {"seeded_skus": count, "as_of": end_date.isoformat(), "db_path": str(self.db_path)}


def load_skus_from_toko_db(toko_db_path: str | Path, lookback_days: int = 30) -> tuple[list[SKUInput], date]:
    """Read-only bridge from JURAGAN toko.db into SKUInput records with full daily sales series."""
    p = Path(toko_db_path)
    if not p.is_file():
        raise FileNotFoundError(f"toko.db not found: {p}")
    con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        max_date_str = con.execute("SELECT MAX(sold_at) FROM sales").fetchone()[0]
        as_of = date.fromisoformat(max_date_str)
        start = as_of - timedelta(days=lookback_days - 1)
        all_days = [(start + timedelta(days=i)).isoformat() for i in range(lookback_days)]

        products = con.execute(
            """SELECT p.id, p.sku, p.name, p.category, p.unit, p.cost_price, p.sell_price,
                      st.qty AS current_stock, COALESCE(sup.name, 'Default Supplier') AS supplier,
                      COALESCE(sup.lead_time_days, 3) AS lead_time_days
               FROM products p
               JOIN stock st ON st.product_id = p.id
               LEFT JOIN suppliers sup ON sup.id = p.supplier_id
               WHERE p.is_service = 0
               ORDER BY p.sku"""
        ).fetchall()

        sales_rows = con.execute(
            """SELECT product_id, sold_at, SUM(qty) AS qty
               FROM sales
               WHERE sold_at BETWEEN ? AND ?
               GROUP BY product_id, sold_at""",
            (start.isoformat(), as_of.isoformat()),
        ).fetchall()
        sales_map: dict[tuple[int, str], float] = {
            (int(r["product_id"]), str(r["sold_at"])): float(r["qty"]) for r in sales_rows
        }

        skus: list[SKUInput] = []
        for pr in products:
            pid = int(pr["id"])
            series = tuple(sales_map.get((pid, d), 0.0) for d in all_days)
            skus.append(
                SKUInput(
                    sku=pr["sku"],
                    name=pr["name"],
                    brand=pr["category"],
                    warehouse="TOKO-MAIN",
                    category=pr["category"],
                    supplier=pr["supplier"],
                    unit=pr["unit"],
                    current_stock=int(pr["current_stock"]),
                    cost_price_idr=float(pr["cost_price"]),
                    sell_price_idr=float(pr["sell_price"]),
                    lead_time_days=float(pr["lead_time_days"]),
                    moq=1,
                    daily_sales=series,
                )
            )
        return skus, as_of
    finally:
        con.close()
