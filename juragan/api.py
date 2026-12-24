"""FastAPI REST API for JURAGAN Inventory Intelligence, Alerting, and Restock Planning."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from . import __version__
from .inventory import ForecastConfig, InventoryIntelligenceEngine, SKUInput
from .inventory_db import InventoryRepository, load_skus_from_toko_db


class SKUImportItem(BaseModel):
    sku: str = Field(..., min_length=1)
    name: str
    brand: str = "General"
    warehouse: str = "MAIN"
    category: str = "General"
    supplier: str = "Default Supplier"
    unit: str = "pcs"
    current_stock: int = Field(..., ge=0)
    cost_price_idr: float = Field(..., ge=0)
    sell_price_idr: float = Field(..., ge=0)
    lead_time_days: float = Field(default=3.0, ge=0)
    moq: int = Field(default=1, ge=1)
    daily_sales: list[float] = Field(default_factory=list)
    avg_daily_sales: float | None = None
    demand_std_dev: float | None = None


class ImportRequest(BaseModel):
    skus: list[SKUImportItem] = Field(..., min_length=1)


class AnalyzeRequest(BaseModel):
    skus: list[SKUImportItem] | None = None
    ewma_alpha: float = Field(default=0.3, gt=0.0, le=1.0)
    velocity_method: Literal["ewma", "sma", "blended"] = "ewma"
    service_level: float = Field(default=0.95, ge=0.5, lt=1.0)
    live_campaign_multiplier: float = Field(default=1.0, gt=0.0)
    target_days: int = Field(default=14, ge=1, le=90)
    overstock_days_threshold: float = Field(default=60.0, gt=0.0)
    ordering_cost_idr: float = Field(default=50_000.0, ge=0.0)
    holding_cost_rate: float = Field(default=0.20, gt=0.0)


def _to_sku_input(item: SKUImportItem) -> SKUInput:
    return SKUInput(
        sku=item.sku,
        name=item.name,
        brand=item.brand,
        warehouse=item.warehouse,
        category=item.category,
        supplier=item.supplier,
        unit=item.unit,
        current_stock=item.current_stock,
        cost_price_idr=item.cost_price_idr,
        sell_price_idr=item.sell_price_idr,
        lead_time_days=item.lead_time_days,
        moq=item.moq,
        daily_sales=tuple(item.daily_sales),
        avg_daily_sales=item.avg_daily_sales,
        demand_std_dev=item.demand_std_dev,
    )


def create_app(
    inventory_db: str | Path | None = None,
    toko_db: str | Path | None = None,
    auto_seed: bool = False,
) -> FastAPI:
    db_path = Path(inventory_db or os.environ.get("JURAGAN_INVENTORY_DB", "data/inventory.db"))
    toko_path = Path(toko_db or os.environ.get("JURAGAN_DB", "data/toko.db"))
    repo = InventoryRepository(db_path)
    if auto_seed and repo.sku_count() == 0:
        repo.seed_demo_inventory()
    engine = InventoryIntelligenceEngine()

    app = FastAPI(
        title="JURAGAN Inventory Intelligence API",
        description="Indonesian e-commerce/retail SKU forecasting, ROP/EOQ, ABC-XYZ classification, and automated restock PO planner.",
        version=__version__,
    )

    def _load_active_skus() -> list[SKUInput]:
        skus = repo.load_skus()
        if not skus and toko_path.is_file():
            skus, _ = load_skus_from_toko_db(toko_path)
        return skus

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "juragan",
            "version": __version__,
            "inventory_db": str(repo.db_path),
            "sku_count": repo.sku_count(),
        }

    @app.post("/v1/inventory/seed")
    def seed_inventory() -> dict[str, Any]:
        return repo.seed_demo_inventory()

    @app.post("/v1/inventory/import")
    def import_inventory(payload: ImportRequest) -> dict[str, Any]:
        skus = [_to_sku_input(x) for x in payload.skus]
        count = repo.upsert_skus(skus)
        return {"ok": True, "imported": count, "total_skus": repo.sku_count()}

    @app.post("/v1/inventory/analyze")
    def analyze_inventory(payload: AnalyzeRequest) -> dict[str, Any]:
        skus = [_to_sku_input(x) for x in payload.skus] if payload.skus else _load_active_skus()
        if not skus:
            raise HTTPException(status_code=404, detail="No SKUs available. Import SKUs or call /v1/inventory/seed first.")
        cfg = ForecastConfig(
            ewma_alpha=payload.ewma_alpha,
            velocity_method=payload.velocity_method,
            service_level=payload.service_level,
            live_campaign_multiplier=payload.live_campaign_multiplier,
            target_days=payload.target_days,
            overstock_days_threshold=payload.overstock_days_threshold,
            ordering_cost_idr=payload.ordering_cost_idr,
            holding_cost_rate=payload.holding_cost_rate,
        )
        res = engine.analyze(skus, config=cfg)
        res.pop("_raw_items", None)
        return res

    @app.get("/v1/inventory/alerts")
    def inventory_alerts(
        brand: str | None = Query(default=None),
        warehouse: str | None = Query(default=None),
        status: str | None = Query(default=None),
        include_healthy: bool = Query(default=False),
        campaign_multiplier: float = Query(default=1.0, gt=0.0),
        service_level: float = Query(default=0.95, ge=0.5, lt=1.0),
        alpha: float = Query(default=0.3, gt=0.0, le=1.0),
        velocity_method: Literal["ewma", "sma", "blended"] = Query(default="ewma"),
        overstock_days: float = Query(default=60.0, gt=0.0),
    ) -> dict[str, Any]:
        skus = _load_active_skus()
        if not skus:
            raise HTTPException(status_code=404, detail="No SKUs available. Import SKUs or call /v1/inventory/seed first.")
        cfg = ForecastConfig(
            ewma_alpha=alpha,
            velocity_method=velocity_method,
            service_level=service_level,
            live_campaign_multiplier=campaign_multiplier,
            overstock_days_threshold=overstock_days,
        )
        analysis = engine.analyze(skus, config=cfg)
        return engine.build_alerts(
            analysis,
            brand=brand,
            warehouse=warehouse,
            status=status,
            include_healthy=include_healthy,
        )

    @app.get("/v1/inventory/restock-plan")
    def inventory_restock_plan(
        brand: str | None = Query(default=None),
        warehouse: str | None = Query(default=None),
        supplier: str | None = Query(default=None),
        target_days: int = Query(default=14, ge=1, le=90),
        campaign_multiplier: float = Query(default=1.0, gt=0.0),
        service_level: float = Query(default=0.95, ge=0.5, lt=1.0),
        alpha: float = Query(default=0.3, gt=0.0, le=1.0),
        velocity_method: Literal["ewma", "sma", "blended"] = Query(default="ewma"),
        ordering_cost_idr: float = Query(default=50_000.0, ge=0.0),
        holding_cost_rate: float = Query(default=0.20, gt=0.0),
        save_po: bool = Query(default=False),
    ) -> dict[str, Any]:
        skus = _load_active_skus()
        if not skus:
            raise HTTPException(status_code=404, detail="No SKUs available. Import SKUs or call /v1/inventory/seed first.")
        cfg = ForecastConfig(
            ewma_alpha=alpha,
            velocity_method=velocity_method,
            service_level=service_level,
            live_campaign_multiplier=campaign_multiplier,
            target_days=target_days,
            ordering_cost_idr=ordering_cost_idr,
            holding_cost_rate=holding_cost_rate,
        )
        analysis = engine.analyze(skus, config=cfg)
        plan = engine.build_restock_plan(
            analysis,
            brand=brand,
            warehouse=warehouse,
            supplier=supplier,
        )
        if save_po:
            plan["saved_po_count"] = repo.save_po_drafts(plan)
        return plan

    @app.get("/v1/inventory/po-drafts")
    def list_po_drafts() -> dict[str, Any]:
        drafts = repo.list_po_drafts()
        return {"count": len(drafts), "purchase_orders": drafts}

    return app


app = create_app()
