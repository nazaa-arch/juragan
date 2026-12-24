"""Comprehensive pytest suite for JURAGAN Inventory Intelligence, ROP/EOQ Engine,
ABC-XYZ Classification, Multi-Brand Alerting, PO Restock Planner, SQLite Persistence,
FastAPI REST API, and CLI commands.
"""

from __future__ import annotations

import json
import math
from datetime import date

import pytest
from fastapi.testclient import TestClient

from juragan import __version__
from juragan.api import create_app
from juragan.cli import main as cli_main
from juragan.data import build_database
from juragan.inventory import (
    ForecastConfig,
    InventoryIntelligenceEngine,
    SKUInput,
    compute_days_of_supply,
    compute_demand_std,
    compute_eoq,
    compute_ewma,
    compute_reorder_point,
    compute_safety_stock,
    compute_sma,
    z_score_for_service_level,
)
from juragan.inventory_db import InventoryRepository, load_skus_from_toko_db

# ------------------------------------------------------------------ Math Core


def test_ewma_sma_and_std_math():
    series = [10.0, 12.0, 14.0, 20.0]
    assert compute_sma(series) == pytest.approx(14.0)
    # Manual EWMA with alpha=0.5: 10 -> 11 -> 12.5 -> 16.25
    assert compute_ewma(series, alpha=0.5) == pytest.approx(16.25)
    # EWMA with higher alpha reacts faster to recent surge than SMA
    assert compute_ewma(series, alpha=0.5) > compute_sma(series)
    assert compute_demand_std(series) == pytest.approx(4.3204938, rel=1e-5)
    assert compute_ewma([]) == 0.0
    assert compute_sma([]) == 0.0
    assert compute_demand_std([5.0]) == 0.0


def test_safety_stock_rop_dos_and_eoq_formulas():
    z95 = z_score_for_service_level(0.95)
    assert z95 == pytest.approx(1.6448536, rel=1e-5)
    z99 = z_score_for_service_level(0.99)
    assert z99 == pytest.approx(2.3263479, rel=1e-5)

    sigma_d = 5.0
    lead_time = 4.0
    ss = compute_safety_stock(sigma_d, lead_time, service_level=0.95)
    assert ss == pytest.approx(z95 * 5.0 * math.sqrt(4.0), rel=1e-6)

    rop = compute_reorder_point(daily_velocity=20.0, lead_time_days=4.0, safety_stock=ss)
    assert rop == pytest.approx(80.0 + ss, rel=1e-6)

    assert compute_days_of_supply(100, 20.0) == pytest.approx(5.0)
    assert compute_days_of_supply(100, 0.0) is None

    # EOQ = sqrt(2 * (20*365) * 50000 / (25000 * 0.20)) = sqrt(730_000_000 / 5000) = sqrt(146000)
    eoq = compute_eoq(daily_velocity=20.0, unit_cost_idr=25_000.0, ordering_cost_idr=50_000.0, holding_cost_rate=0.20)
    assert eoq == pytest.approx(math.sqrt(146_000.0), rel=1e-6)
    assert compute_eoq(0.0, 25_000.0) == 0.0
    assert compute_eoq(20.0, 0.0) == 0.0


def test_validation_guards():
    with pytest.raises(ValueError):
        SKUInput(sku="", name="Bad", current_stock=1, cost_price_idr=100, sell_price_idr=200)
    with pytest.raises(ValueError):
        SKUInput(sku="X-1", name="Bad", current_stock=-1, cost_price_idr=100, sell_price_idr=200)
    with pytest.raises(ValueError):
        SKUInput(sku="X-1", name="Bad", current_stock=1, cost_price_idr=100, sell_price_idr=200, moq=0)
    with pytest.raises(ValueError):
        ForecastConfig(ewma_alpha=0.0)
    with pytest.raises(ValueError):
        ForecastConfig(service_level=1.0)
    with pytest.raises(ValueError):
        ForecastConfig(live_campaign_multiplier=0.0)


# ------------------------------------------------------------------ Campaign Surge & Classification


def test_live_campaign_multiplier_escalates_demand_and_status():
    sku = SKUInput(
        sku="FLASH-001",
        name="Kopi Arabika 250g",
        brand="Kopi Nusantara",
        warehouse="WH-JKT",
        supplier="CV Roastery",
        current_stock=110,
        cost_price_idr=45_000,
        sell_price_idr=75_000,
        lead_time_days=4.0,
        moq=10,
        daily_sales=(10.0, 12.0, 11.0, 9.0, 10.0, 11.0, 12.0),
    )
    engine = InventoryIntelligenceEngine()
    base = engine.analyze([sku], config=ForecastConfig(live_campaign_multiplier=1.0), as_of=date(2026, 12, 1))
    surge = engine.analyze([sku], config=ForecastConfig(live_campaign_multiplier=2.5), as_of=date(2026, 12, 12))

    b_item = base["items"][0]
    s_item = surge["items"][0]

    assert b_item["stock_status"] == "HEALTHY"
    assert s_item["effective_daily_velocity"] == pytest.approx(b_item["base_daily_velocity"] * 2.5, rel=1e-2)
    assert s_item["safety_stock"] == pytest.approx(b_item["safety_stock"] * 2.5, rel=1e-2)
    assert s_item["reorder_point"] == pytest.approx(b_item["reorder_point"] * 2.5, rel=1e-2)
    assert s_item["days_of_supply"] < b_item["days_of_supply"]
    assert s_item["eoq"] == pytest.approx(b_item["eoq"] * math.sqrt(2.5), rel=1e-2)
    # 110 stock / ~27.5 daily velocity = ~4.0 DOS <= ROP (~118) => escalates out of HEALTHY
    assert s_item["stock_status"] in ("LOW_STOCK", "CRITICAL_STOCKOUT")
    assert s_item["recommended_order_qty"] > 0
    assert s_item["recommended_order_qty"] % 10 == 0


def test_abc_xyz_classification_and_all_four_statuses():
    skus = [
        # High revenue, very stable demand (AX), stock below lead time -> CRITICAL_STOCKOUT
        SKUInput(
            sku="SKU-AX",
            name="Beras 5kg",
            brand="BrandA",
            warehouse="WH-JKT",
            supplier="Sup-1",
            current_stock=20,
            cost_price_idr=65_000,
            sell_price_idr=80_000,
            lead_time_days=3.0,
            moq=5,
            daily_sales=(30.0, 31.0, 29.0, 30.0, 30.0, 31.0, 29.0),
        ),
        # Medium revenue, moderate volatility (BY), stock <= ROP but >= lead_time -> LOW_STOCK
        SKUInput(
            sku="SKU-BY",
            name="Minyak 2L",
            brand="BrandA",
            warehouse="WH-JKT",
            supplier="Sup-1",
            current_stock=50,
            cost_price_idr=30_000,
            sell_price_idr=36_000,
            lead_time_days=3.0,
            moq=6,
            daily_sales=(2.0, 20.0, 4.0, 22.0, 3.0, 19.0, 14.0),
        ),
        # Moderate/low revenue, stable (X), ample stock -> HEALTHY
        SKUInput(
            sku="SKU-HX",
            name="Gula 1kg",
            brand="BrandB",
            warehouse="WH-SBY",
            supplier="Sup-2",
            current_stock=250,
            cost_price_idr=15_000,
            sell_price_idr=18_000,
            lead_time_days=3.0,
            moq=10,
            daily_sales=(10.0, 10.0, 11.0, 9.0, 10.0, 10.0, 10.0),
        ),
        # Erratic/zero sales, high stock -> OVERSTOCK_SLOW_MOVER + CZ
        SKUInput(
            sku="SKU-CZ",
            name="Chia Seed 250g",
            brand="BrandB",
            warehouse="WH-BDG",
            supplier="Sup-2",
            current_stock=400,
            cost_price_idr=25_000,
            sell_price_idr=40_000,
            lead_time_days=5.0,
            moq=10,
            daily_sales=(0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.0),
        ),
    ]
    engine = InventoryIntelligenceEngine()
    res = engine.analyze(skus, as_of=date(2026, 11, 22))
    by_sku = {it["sku"]: it for it in res["items"]}

    assert by_sku["SKU-AX"]["stock_status"] == "CRITICAL_STOCKOUT"
    assert by_sku["SKU-AX"]["abc_xyz_class"] == "AX"

    assert by_sku["SKU-BY"]["stock_status"] == "LOW_STOCK"
    assert by_sku["SKU-BY"]["xyz_class"] == "Y"

    assert by_sku["SKU-HX"]["stock_status"] == "HEALTHY"
    assert by_sku["SKU-HX"]["recommended_order_qty"] == 0

    assert by_sku["SKU-CZ"]["stock_status"] == "OVERSTOCK_SLOW_MOVER"
    assert by_sku["SKU-CZ"]["abc_xyz_class"] == "CZ"
    assert res["summary"]["overstock_capital_tied_idr"] == pytest.approx(400 * 25_000)


# ------------------------------------------------------------------ Multi-Brand Alerts & PO Planner


def test_multi_brand_alerts_and_po_restock_plan(tmp_path):
    repo = InventoryRepository(tmp_path / "inv.db")
    seed_info = repo.seed_demo_inventory()
    assert seed_info["seeded_skus"] == 16

    skus = repo.load_skus()
    engine = InventoryIntelligenceEngine()
    analysis = engine.analyze(skus, config=ForecastConfig(live_campaign_multiplier=1.5), as_of=date(2026, 12, 12))

    alerts = engine.build_alerts(analysis)
    assert alerts["alert_count"] >= 4
    assert alerts["status_counts"]["CRITICAL_STOCKOUT"] >= 1
    assert alerts["status_counts"]["OVERSTOCK_SLOW_MOVER"] >= 1
    assert "*[JURAGAN INVENTORY ALERT]*" in alerts["whatsapp_summary"]
    assert "**[JURAGAN INVENTORY ALERT]**" in alerts["telegram_summary"]

    # Brand filter works
    brand_alerts = engine.build_alerts(analysis, brand="Kopi Nusantara Roasters")
    assert brand_alerts["alert_count"] >= 1
    assert all(a["brand"] == "Kopi Nusantara Roasters" for a in brand_alerts["alerts"])

    plan = engine.build_restock_plan(analysis)
    assert plan["po_count"] >= 2
    assert plan["purchase_orders"][0]["po_number"] == "PO-20261212-001"
    assert plan["purchase_orders"][0]["priority"] == "P1_URGENT"
    assert plan["grand_total_working_capital_idr"] == pytest.approx(
        sum(po["estimated_working_capital_idr"] for po in plan["purchase_orders"]), rel=1e-6
    )
    assert plan["grand_total_working_capital_idr"] == pytest.approx(
        sum(plan["by_brand_capital_idr"].values()), rel=1e-6
    )
    assert "*[JURAGAN RESTOCK PO PLAN]*" in plan["whatsapp_summary"]
    assert "**[JURAGAN RESTOCK PO PLAN]**" in plan["telegram_summary"]

    saved = repo.save_po_drafts(plan)
    assert saved == plan["po_count"]
    loaded_drafts = repo.list_po_drafts()
    assert len(loaded_drafts) == saved
    assert loaded_drafts[0]["po_number"] == "PO-20261212-001"


# ------------------------------------------------------------------ Persistence, CSV/JSON Import & toko.db Bridge


def test_csv_json_import_and_toko_db_bridge(tmp_path):
    repo = InventoryRepository(tmp_path / "inv.db")

    csv_file = tmp_path / "skus.csv"
    csv_file.write_text(
        "sku,name,brand,warehouse,supplier,current_stock,cost_price_idr,sell_price_idr,lead_time_days,moq,daily_sales\n"
        "CSV-01,Kopi Susu 1L,Kopi Kita,WH-JKT,CV Kopi,15,20000,32000,3,6,12;14;11;13;15\n",
        encoding="utf-8",
    )
    res_csv = repo.import_csv(csv_file)
    assert res_csv == {"mode": "skus", "rows_imported": 1}

    hist_csv = tmp_path / "sales_hist.csv"
    hist_csv.write_text(
        "sku,warehouse,sold_at,qty\n"
        "CSV-01,WH-JKT,2026-12-01,25\n",
        encoding="utf-8",
    )
    res_hist = repo.import_csv(hist_csv)
    assert res_hist == {"mode": "sales_history", "rows_imported": 1}

    json_file = tmp_path / "skus.json"
    json_file.write_text(
        json.dumps(
            {
                "skus": [
                    {
                        "sku": "JSN-01",
                        "name": "Teh Melati 500g",
                        "brand": "Teh Nusantara",
                        "warehouse": "WH-SBY",
                        "supplier": "PT Teh Jaya",
                        "current_stock": 8,
                        "cost_price_idr": 18000,
                        "sell_price_idr": 29000,
                        "lead_time_days": 4,
                        "moq": 5,
                        "daily_sales": [10, 12, 9, 11, 13],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    res_json = repo.import_json(json_file)
    assert res_json == {"mode": "skus", "rows_imported": 1}
    assert repo.sku_count() == 2

    loaded = {s.sku: s for s in repo.load_skus()}
    assert len(loaded["CSV-01"].daily_sales) == 6
    assert loaded["JSN-01"].brand == "Teh Nusantara"

    # Bridge from toko.db
    toko_db = build_database(tmp_path / "toko.db")
    toko_skus, as_of = load_skus_from_toko_db(toko_db, lookback_days=30)
    assert len(toko_skus) >= 20
    assert isinstance(as_of, date)
    assert all(len(s.daily_sales) == 30 for s in toko_skus)


# ------------------------------------------------------------------ FastAPI REST API


def test_fastapi_endpoints_end_to_end(tmp_path):
    app = create_app(
        inventory_db=tmp_path / "api_inv.db",
        toko_db=tmp_path / "nonexistent_toko.db",
        auto_seed=False,
    )
    client = TestClient(app)

    r_health = client.get("/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["sku_count"] == 0

    # Empty DB returns 404 on alerts/restock-plan
    assert client.get("/v1/inventory/alerts").status_code == 404
    assert client.get("/v1/inventory/restock-plan").status_code == 404

    # Seed synthetic dataset
    r_seed = client.post("/v1/inventory/seed")
    assert r_seed.status_code == 200
    assert r_seed.json()["seeded_skus"] == 16

    # Import an extra SKU via REST
    r_imp = client.post(
        "/v1/inventory/import",
        json={
            "skus": [
                {
                    "sku": "API-001",
                    "name": "Minyak Kelapa 1L",
                    "brand": "Sehat Alami",
                    "warehouse": "WH-JKT",
                    "supplier": "PT Herbal Jaya",
                    "current_stock": 5,
                    "cost_price_idr": 40000,
                    "sell_price_idr": 62000,
                    "lead_time_days": 3,
                    "moq": 6,
                    "daily_sales": [8, 9, 10, 7, 11],
                }
            ]
        },
    )
    assert r_imp.status_code == 200
    assert r_imp.json()["total_skus"] == 17

    # Analyze with 12.12 campaign surge multiplier
    r_an = client.post("/v1/inventory/analyze", json={"live_campaign_multiplier": 2.0, "velocity_method": "blended"})
    assert r_an.status_code == 200
    an_data = r_an.json()
    assert an_data["summary"]["total_skus"] == 17
    assert an_data["config"]["live_campaign_multiplier"] == 2.0

    # Alerts endpoint
    r_al = client.get("/v1/inventory/alerts", params={"brand": "Sehat Alami", "campaign_multiplier": 1.8})
    assert r_al.status_code == 200
    al_data = r_al.json()
    assert al_data["alert_count"] >= 1
    assert "whatsapp_summary" in al_data and "telegram_summary" in al_data

    # Restock plan endpoint + save PO drafts
    r_rp = client.get(
        "/v1/inventory/restock-plan",
        params={"campaign_multiplier": 1.5, "target_days": 14, "save_po": "true"},
    )
    assert r_rp.status_code == 200
    rp_data = r_rp.json()
    assert rp_data["po_count"] >= 1
    assert rp_data["saved_po_count"] == rp_data["po_count"]

    r_po = client.get("/v1/inventory/po-drafts")
    assert r_po.status_code == 200
    assert r_po.json()["count"] == rp_data["po_count"]


# ------------------------------------------------------------------ CLI Commands


def test_cli_inventory_commands(tmp_path, capsys):
    inv_db = str(tmp_path / "cli_inv.db")

    cli_main(["--inventory-db", inv_db, "seed-inventory", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert out["seeded_skus"] == 16

    csv_file = tmp_path / "extra.csv"
    csv_file.write_text(
        "sku,name,brand,warehouse,supplier,current_stock,cost_price_idr,sell_price_idr,lead_time_days,moq,daily_sales\n"
        "CLI-01,Susu Oat 1L,Sehat Alami,WH-JKT,PT Herbal Jaya,3,28000,42000,3,6,10;12;11;14\n",
        encoding="utf-8",
    )
    cli_main(["--inventory-db", inv_db, "import-skus", str(csv_file), "--json"])
    imp_out = json.loads(capsys.readouterr().out)
    assert imp_out["rows_imported"] == 1

    cli_main(["--inventory-db", inv_db, "analyze", "--campaign-multiplier", "1.5", "--json"])
    an_out = json.loads(capsys.readouterr().out)
    assert an_out["summary"]["total_skus"] == 17
    assert an_out["config"]["live_campaign_multiplier"] == 1.5

    cli_main(["--inventory-db", inv_db, "alerts", "--format", "telegram", "--campaign-multiplier", "1.5"])
    tg_out = capsys.readouterr().out
    assert "**[JURAGAN INVENTORY ALERT]**" in tg_out

    cli_main(["--inventory-db", inv_db, "restock-plan", "--format", "json", "--save-po"])
    rp_out = json.loads(capsys.readouterr().out)
    assert rp_out["po_count"] >= 1
    assert rp_out["saved_po_count"] == rp_out["po_count"]
