"""Production-grade Inventory Forecasting, ROP/EOQ Engine, ABC-XYZ Classification,
Multi-Brand SKU Alerting, and Purchase Order (PO) Restock Planner for Indonesian e-commerce/retail.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from statistics import NormalDist, stdev
from typing import Any, Literal, Sequence

from .store import rupiah

StockStatus = Literal["CRITICAL_STOCKOUT", "LOW_STOCK", "HEALTHY", "OVERSTOCK_SLOW_MOVER"]
VelocityMethod = Literal["ewma", "sma", "blended"]

STATUS_PRIORITY: dict[str, int] = {
    "CRITICAL_STOCKOUT": 0,
    "LOW_STOCK": 1,
    "OVERSTOCK_SLOW_MOVER": 2,
    "HEALTHY": 3,
}

PO_PRIORITY_ORDER: dict[str, int] = {
    "P1_URGENT": 0,
    "P2_HIGH": 1,
    "P3_NORMAL": 2,
}


@dataclass(frozen=True)
class SKUInput:
    """Input record for a single SKU at a specific warehouse."""

    sku: str
    name: str
    current_stock: int
    cost_price_idr: float
    sell_price_idr: float
    brand: str = "General"
    warehouse: str = "MAIN"
    category: str = "General"
    supplier: str = "Default Supplier"
    unit: str = "pcs"
    lead_time_days: float = 3.0
    moq: int = 1
    daily_sales: tuple[float, ...] = field(default_factory=tuple)
    avg_daily_sales: float | None = None
    demand_std_dev: float | None = None

    def __post_init__(self) -> None:
        if not self.sku or not self.sku.strip():
            raise ValueError("sku must be non-empty")
        if self.current_stock < 0:
            raise ValueError(f"current_stock cannot be negative for {self.sku}")
        if self.cost_price_idr < 0 or self.sell_price_idr < 0:
            raise ValueError(f"prices cannot be negative for {self.sku}")
        if self.lead_time_days < 0:
            raise ValueError(f"lead_time_days cannot be negative for {self.sku}")
        if self.moq < 1:
            raise ValueError(f"moq must be >= 1 for {self.sku}")


@dataclass(frozen=True)
class ForecastConfig:
    """Configuration for velocity forecasting, safety stock, ROP, EOQ, and ABC-XYZ."""

    ewma_alpha: float = 0.3
    velocity_method: VelocityMethod = "ewma"
    service_level: float = 0.95
    live_campaign_multiplier: float = 1.0
    target_days: int = 14
    overstock_days_threshold: float = 60.0
    ordering_cost_idr: float = 50_000.0
    holding_cost_rate: float = 0.20
    abc_a_threshold: float = 0.80
    abc_b_threshold: float = 0.95
    xyz_x_cv: float = 0.50
    xyz_y_cv: float = 1.00

    def __post_init__(self) -> None:
        if not (0.0 < self.ewma_alpha <= 1.0):
            raise ValueError("ewma_alpha must be in (0, 1]")
        if self.velocity_method not in ("ewma", "sma", "blended"):
            raise ValueError("velocity_method must be one of: ewma, sma, blended")
        if not (0.5 <= self.service_level < 1.0):
            raise ValueError("service_level must be in [0.5, 1.0)")
        if self.live_campaign_multiplier <= 0.0:
            raise ValueError("live_campaign_multiplier must be > 0")
        if self.target_days < 1:
            raise ValueError("target_days must be >= 1")
        if self.overstock_days_threshold <= 0.0:
            raise ValueError("overstock_days_threshold must be > 0")
        if self.ordering_cost_idr < 0.0:
            raise ValueError("ordering_cost_idr must be >= 0")
        if self.holding_cost_rate <= 0.0:
            raise ValueError("holding_cost_rate must be > 0")


# ------------------------------------------------------------------ Math Core


def compute_ewma(series: Sequence[float], alpha: float = 0.3) -> float:
    """Compute Exponentially Weighted Moving Average (EWMA) of daily demand."""
    if not (0.0 < alpha <= 1.0):
        raise ValueError("alpha must be in (0, 1]")
    if not series:
        return 0.0
    val = float(series[0])
    for x in series[1:]:
        val = alpha * float(x) + (1.0 - alpha) * val
    return max(0.0, val)


def compute_sma(series: Sequence[float]) -> float:
    """Compute Simple Moving Average (SMA) of daily demand."""
    if not series:
        return 0.0
    return max(0.0, sum(float(x) for x in series) / len(series))


def compute_demand_std(series: Sequence[float]) -> float:
    """Compute sample standard deviation (sigma_d) of daily demand."""
    if len(series) < 2:
        return 0.0
    return max(0.0, float(stdev(float(x) for x in series)))


def z_score_for_service_level(service_level: float = 0.95) -> float:
    """Return standard normal Z-score for target cycle service level."""
    if not (0.5 <= service_level < 1.0):
        raise ValueError("service_level must be in [0.5, 1.0)")
    return NormalDist().inv_cdf(service_level)


def compute_safety_stock(sigma_d: float, lead_time_days: float, service_level: float = 0.95) -> float:
    """Safety Stock = z * sigma_d * sqrt(lead_time_days)."""
    z = z_score_for_service_level(service_level)
    return max(0.0, z * max(0.0, sigma_d) * math.sqrt(max(0.0, lead_time_days)))


def compute_reorder_point(daily_velocity: float, lead_time_days: float, safety_stock: float) -> float:
    """Reorder Point (ROP) = daily_velocity * lead_time_days + safety_stock."""
    return max(0.0, daily_velocity) * max(0.0, lead_time_days) + max(0.0, safety_stock)


def compute_days_of_supply(current_stock: float, daily_velocity: float) -> float | None:
    """Days of Supply (DOS) = current_stock / daily_velocity (None if velocity <= 0)."""
    if daily_velocity <= 0.0:
        return None
    return max(0.0, float(current_stock)) / daily_velocity


def compute_eoq(
    daily_velocity: float,
    unit_cost_idr: float,
    ordering_cost_idr: float = 50_000.0,
    holding_cost_rate: float = 0.20,
) -> float:
    """Economic Order Quantity: sqrt((2 * annual_demand * ordering_cost) / (unit_cost * holding_cost_rate))."""
    annual_demand = max(0.0, daily_velocity) * 365.0
    holding_cost = max(0.0, unit_cost_idr) * holding_cost_rate
    if annual_demand <= 0.0 or holding_cost <= 0.0 or ordering_cost_idr <= 0.0:
        return 0.0
    return math.sqrt((2.0 * annual_demand * ordering_cost_idr) / holding_cost)


def _round_up_moq(qty: float, moq: int) -> int:
    if qty <= 0.0:
        return 0
    step = max(1, int(moq))
    return int(math.ceil(qty / step) * step)


# ------------------------------------------------------------------ Engine


class InventoryIntelligenceEngine:
    """Forecasting, ROP/EOQ, ABC-XYZ classification, alerting, and PO planning engine."""

    def analyze(
        self,
        skus: Sequence[SKUInput],
        config: ForecastConfig | None = None,
        as_of: date | None = None,
    ) -> dict[str, Any]:
        cfg = config or ForecastConfig()
        as_of_date = as_of or date.today()
        z = z_score_for_service_level(cfg.service_level)

        analyzed: list[dict[str, Any]] = []
        for item in skus:
            if item.daily_sales:
                sma = compute_sma(item.daily_sales)
                ewma = compute_ewma(item.daily_sales, alpha=cfg.ewma_alpha)
                sigma_d = compute_demand_std(item.daily_sales)
            else:
                base_v = max(0.0, float(item.avg_daily_sales or 0.0))
                sma = base_v
                ewma = base_v
                sigma_d = max(0.0, float(item.demand_std_dev or 0.0))

            if cfg.velocity_method == "ewma":
                base_velocity = ewma
            elif cfg.velocity_method == "sma":
                base_velocity = sma
            else:
                base_velocity = 0.6 * ewma + 0.4 * sma

            eff_velocity = base_velocity * cfg.live_campaign_multiplier
            eff_sigma = sigma_d * cfg.live_campaign_multiplier

            safety_stock = compute_safety_stock(eff_sigma, item.lead_time_days, cfg.service_level)
            rop = compute_reorder_point(eff_velocity, item.lead_time_days, safety_stock)
            dos = compute_days_of_supply(item.current_stock, eff_velocity)
            eoq = compute_eoq(
                eff_velocity,
                item.cost_price_idr,
                ordering_cost_idr=cfg.ordering_cost_idr,
                holding_cost_rate=cfg.holding_cost_rate,
            )

            cv = (sigma_d / sma) if sma > 0.0 else None
            if cv is None or cv > cfg.xyz_y_cv:
                xyz = "Z"
            elif cv <= cfg.xyz_x_cv:
                xyz = "X"
            else:
                xyz = "Y"

            if item.current_stock <= 0 or (dos is not None and dos < item.lead_time_days):
                status: StockStatus = "CRITICAL_STOCKOUT"
            elif eff_velocity > 0.0 and item.current_stock <= rop:
                status = "LOW_STOCK"
            elif (item.current_stock > 0 and eff_velocity <= 0.0) or (
                dos is not None and dos > cfg.overstock_days_threshold
            ):
                status = "OVERSTOCK_SLOW_MOVER"
            else:
                status = "HEALTHY"

            annual_revenue_idr = round(eff_velocity * 365.0 * item.sell_price_idr, 2)
            inventory_value_idr = round(item.current_stock * item.cost_price_idr, 2)

            target_stock = rop + (eff_velocity * cfg.target_days)
            replenishment_gap = max(0.0, target_stock - item.current_stock)
            if status in ("CRITICAL_STOCKOUT", "LOW_STOCK"):
                raw_order_qty = max(replenishment_gap, eoq)
            else:
                raw_order_qty = 0.0
            rec_order_qty = _round_up_moq(raw_order_qty, item.moq)
            est_order_cost = round(rec_order_qty * item.cost_price_idr, 2)

            analyzed.append(
                {
                    "sku": item.sku,
                    "name": item.name,
                    "brand": item.brand,
                    "warehouse": item.warehouse,
                    "category": item.category,
                    "supplier": item.supplier,
                    "unit": item.unit,
                    "current_stock": item.current_stock,
                    "cost_price_idr": item.cost_price_idr,
                    "sell_price_idr": item.sell_price_idr,
                    "lead_time_days": item.lead_time_days,
                    "moq": item.moq,
                    "sma_daily_velocity": round(sma, 3),
                    "ewma_daily_velocity": round(ewma, 3),
                    "base_daily_velocity": round(base_velocity, 3),
                    "effective_daily_velocity": round(eff_velocity, 3),
                    "demand_std_dev": round(sigma_d, 3),
                    "effective_demand_std_dev": round(eff_sigma, 3),
                    "cv": round(cv, 3) if cv is not None else None,
                    "z_score": round(z, 4),
                    "safety_stock": round(safety_stock, 2),
                    "reorder_point": round(rop, 2),
                    "days_of_supply": round(dos, 1) if dos is not None else None,
                    "eoq": round(eoq, 2),
                    "stock_status": status,
                    "xyz_class": xyz,
                    "abc_class": "C",  # assigned below
                    "abc_xyz_class": f"C{xyz}",
                    "annual_revenue_idr": annual_revenue_idr,
                    "inventory_value_idr": inventory_value_idr,
                    "inventory_value_rp": rupiah(inventory_value_idr),
                    "recommended_order_qty": rec_order_qty,
                    "estimated_order_cost_idr": est_order_cost,
                    "estimated_order_cost_rp": rupiah(est_order_cost),
                    "_replenishment_gap": replenishment_gap,
                }
            )

        # Assign ABC classes by cumulative annual revenue share
        total_annual_rev = sum(x["annual_revenue_idr"] for x in analyzed)
        ranked = sorted(analyzed, key=lambda x: (-x["annual_revenue_idr"], x["sku"], x["warehouse"]))
        cum_rev = 0.0
        for row in ranked:
            prev_share = (cum_rev / total_annual_rev) if total_annual_rev > 0 else 1.0
            if row["annual_revenue_idr"] <= 0 or total_annual_rev <= 0:
                abc = "C"
            elif prev_share < cfg.abc_a_threshold:
                abc = "A"
            elif prev_share < cfg.abc_b_threshold:
                abc = "B"
            else:
                abc = "C"
            cum_rev += row["annual_revenue_idr"]
            row["abc_class"] = abc
            row["abc_xyz_class"] = f"{abc}{row['xyz_class']}"

        # Sort final SKU list by status priority then DOS ascending
        analyzed.sort(
            key=lambda x: (
                STATUS_PRIORITY[x["stock_status"]],
                x["days_of_supply"] if x["days_of_supply"] is not None else 1e9,
                -x["annual_revenue_idr"],
                x["sku"],
            )
        )

        status_counts = {
            k: sum(1 for x in analyzed if x["stock_status"] == k)
            for k in ("CRITICAL_STOCKOUT", "LOW_STOCK", "HEALTHY", "OVERSTOCK_SLOW_MOVER")
        }
        abc_counts = {k: sum(1 for x in analyzed if x["abc_class"] == k) for k in ("A", "B", "C")}
        abc_xyz_matrix: dict[str, int] = {}
        for x in analyzed:
            cls = x["abc_xyz_class"]
            abc_xyz_matrix[cls] = abc_xyz_matrix.get(cls, 0) + 1

        total_inv_value = round(sum(x["inventory_value_idr"] for x in analyzed), 2)
        overstock_value = round(
            sum(x["inventory_value_idr"] for x in analyzed if x["stock_status"] == "OVERSTOCK_SLOW_MOVER"), 2
        )

        return {
            "as_of": as_of_date.isoformat(),
            "config": {
                "ewma_alpha": cfg.ewma_alpha,
                "velocity_method": cfg.velocity_method,
                "service_level": cfg.service_level,
                "z_score": round(z, 4),
                "live_campaign_multiplier": cfg.live_campaign_multiplier,
                "target_days": cfg.target_days,
                "overstock_days_threshold": cfg.overstock_days_threshold,
                "ordering_cost_idr": cfg.ordering_cost_idr,
                "holding_cost_rate": cfg.holding_cost_rate,
            },
            "summary": {
                "total_skus": len(analyzed),
                "brands": sorted({x["brand"] for x in analyzed}),
                "warehouses": sorted({x["warehouse"] for x in analyzed}),
                "status_counts": status_counts,
                "abc_counts": abc_counts,
                "abc_xyz_matrix": dict(sorted(abc_xyz_matrix.items())),
                "total_inventory_value_idr": total_inv_value,
                "total_inventory_value_rp": rupiah(total_inv_value),
                "overstock_capital_tied_idr": overstock_value,
                "overstock_capital_tied_rp": rupiah(overstock_value),
            },
            "items": [{k: v for k, v in x.items() if not k.startswith("_")} for x in analyzed],
            "_raw_items": analyzed,
        }

    def build_alerts(
        self,
        analysis: dict[str, Any],
        brand: str | None = None,
        warehouse: str | None = None,
        status: str | None = None,
        include_healthy: bool = False,
    ) -> dict[str, Any]:
        items = list(analysis["items"])
        if brand:
            b_low = brand.strip().lower()
            items = [x for x in items if x["brand"].lower() == b_low]
        if warehouse:
            w_low = warehouse.strip().lower()
            items = [x for x in items if x["warehouse"].lower() == w_low]
        if status:
            s_up = status.strip().upper()
            items = [x for x in items if x["stock_status"] == s_up]
        elif not include_healthy:
            items = [x for x in items if x["stock_status"] != "HEALTHY"]

        counts = {
            k: sum(1 for x in items if x["stock_status"] == k)
            for k in ("CRITICAL_STOCKOUT", "LOW_STOCK", "OVERSTOCK_SLOW_MOVER", "HEALTHY")
        }
        est_capital = round(sum(x["estimated_order_cost_idr"] for x in items), 2)
        overstock_cap = round(
            sum(x["inventory_value_idr"] for x in items if x["stock_status"] == "OVERSTOCK_SLOW_MOVER"), 2
        )

        wa = format_whatsapp_alert(
            items,
            as_of=analysis["as_of"],
            campaign_multiplier=analysis["config"]["live_campaign_multiplier"],
            total_restock_idr=est_capital,
            overstock_idr=overstock_cap,
        )
        tg = format_telegram_alert(
            items,
            as_of=analysis["as_of"],
            campaign_multiplier=analysis["config"]["live_campaign_multiplier"],
            total_restock_idr=est_capital,
            overstock_idr=overstock_cap,
        )

        return {
            "as_of": analysis["as_of"],
            "campaign_multiplier": analysis["config"]["live_campaign_multiplier"],
            "filters": {"brand": brand, "warehouse": warehouse, "status": status},
            "alert_count": len(items),
            "status_counts": counts,
            "estimated_restock_capital_idr": est_capital,
            "estimated_restock_capital_rp": rupiah(est_capital),
            "overstock_capital_tied_idr": overstock_cap,
            "overstock_capital_tied_rp": rupiah(overstock_cap),
            "alerts": items,
            "whatsapp_summary": wa,
            "telegram_summary": tg,
        }

    def build_restock_plan(
        self,
        analysis: dict[str, Any],
        brand: str | None = None,
        warehouse: str | None = None,
        supplier: str | None = None,
        include_healthy_below_target: bool = False,
    ) -> dict[str, Any]:
        raw_items = list(analysis.get("_raw_items") or analysis["items"])
        if brand:
            b_low = brand.strip().lower()
            raw_items = [x for x in raw_items if x["brand"].lower() == b_low]
        if warehouse:
            w_low = warehouse.strip().lower()
            raw_items = [x for x in raw_items if x["warehouse"].lower() == w_low]
        if supplier:
            s_low = supplier.strip().lower()
            raw_items = [x for x in raw_items if x["supplier"].lower() == s_low]

        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for item in raw_items:
            qty = item["recommended_order_qty"]
            if qty <= 0 and include_healthy_below_target:
                gap = float(item.get("_replenishment_gap", 0.0))
                qty = _round_up_moq(gap, item["moq"])
            if qty <= 0:
                continue
            line_cost = round(qty * item["cost_price_idr"], 2)
            line = {
                "sku": item["sku"],
                "name": item["name"],
                "brand": item["brand"],
                "warehouse": item["warehouse"],
                "supplier": item["supplier"],
                "unit": item["unit"],
                "stock_status": item["stock_status"],
                "abc_xyz_class": item["abc_xyz_class"],
                "current_stock": item["current_stock"],
                "effective_daily_velocity": item["effective_daily_velocity"],
                "safety_stock": item["safety_stock"],
                "reorder_point": item["reorder_point"],
                "days_of_supply": item["days_of_supply"],
                "eoq": item["eoq"],
                "recommended_order_qty": qty,
                "unit_cost_idr": item["cost_price_idr"],
                "line_total_idr": line_cost,
                "line_total_rp": rupiah(line_cost),
            }
            grouped.setdefault((item["supplier"], item["warehouse"]), []).append(line)

        as_of_compact = analysis["as_of"].replace("-", "")
        drafts: list[dict[str, Any]] = []
        by_brand_capital: dict[str, float] = {}

        for (sup, wh), lines in grouped.items():
            lines.sort(
                key=lambda x: (
                    STATUS_PRIORITY[x["stock_status"]],
                    x["days_of_supply"] if x["days_of_supply"] is not None else 1e9,
                    -x["line_total_idr"],
                )
            )
            has_critical = any(x["stock_status"] == "CRITICAL_STOCKOUT" for x in lines)
            has_ab_low = any(
                x["stock_status"] == "LOW_STOCK" and x["abc_xyz_class"][0] in ("A", "B") for x in lines
            )
            priority = "P1_URGENT" if has_critical else ("P2_HIGH" if has_ab_low else "P3_NORMAL")
            po_capital = round(sum(x["line_total_idr"] for x in lines), 2)
            for ln in lines:
                by_brand_capital[ln["brand"]] = round(
                    by_brand_capital.get(ln["brand"], 0.0) + ln["line_total_idr"], 2
                )
            drafts.append(
                {
                    "po_number": "",  # assigned after sorting
                    "priority": priority,
                    "supplier": sup,
                    "warehouse": wh,
                    "brands": sorted({x["brand"] for x in lines}),
                    "item_count": len(lines),
                    "total_units": sum(x["recommended_order_qty"] for x in lines),
                    "estimated_working_capital_idr": po_capital,
                    "estimated_working_capital_rp": rupiah(po_capital),
                    "items": lines,
                }
            )

        drafts.sort(key=lambda d: (PO_PRIORITY_ORDER[d["priority"]], -d["estimated_working_capital_idr"], d["supplier"]))
        for idx, d in enumerate(drafts, start=1):
            d["po_number"] = f"PO-{as_of_compact}-{idx:03d}"

        grand_total = round(sum(d["estimated_working_capital_idr"] for d in drafts), 2)
        overstock_cap = round(
            sum(x["inventory_value_idr"] for x in raw_items if x["stock_status"] == "OVERSTOCK_SLOW_MOVER"), 2
        )

        wa = format_whatsapp_restock_plan(
            drafts,
            as_of=analysis["as_of"],
            campaign_multiplier=analysis["config"]["live_campaign_multiplier"],
            grand_total_idr=grand_total,
        )
        tg = format_telegram_restock_plan(
            drafts,
            as_of=analysis["as_of"],
            campaign_multiplier=analysis["config"]["live_campaign_multiplier"],
            grand_total_idr=grand_total,
        )

        return {
            "as_of": analysis["as_of"],
            "target_days": analysis["config"]["target_days"],
            "campaign_multiplier": analysis["config"]["live_campaign_multiplier"],
            "service_level": analysis["config"]["service_level"],
            "po_count": len(drafts),
            "grand_total_working_capital_idr": grand_total,
            "grand_total_working_capital_rp": rupiah(grand_total),
            "overstock_capital_tied_idr": overstock_cap,
            "overstock_capital_tied_rp": rupiah(overstock_cap),
            "by_brand_capital_idr": dict(sorted(by_brand_capital.items(), key=lambda kv: -kv[1])),
            "purchase_orders": drafts,
            "whatsapp_summary": wa,
            "telegram_summary": tg,
        }


# ------------------------------------------------------------------ Formatters


def format_whatsapp_alert(
    items: Sequence[dict[str, Any]],
    as_of: str,
    campaign_multiplier: float = 1.0,
    total_restock_idr: float = 0.0,
    overstock_idr: float = 0.0,
) -> str:
    """Format concise WhatsApp-ready alert summary (*bold* syntax)."""
    crit = [x for x in items if x["stock_status"] == "CRITICAL_STOCKOUT"]
    low = [x for x in items if x["stock_status"] == "LOW_STOCK"]
    over = [x for x in items if x["stock_status"] == "OVERSTOCK_SLOW_MOVER"]

    lines = [
        f"*[JURAGAN INVENTORY ALERT]* ({as_of})",
        f"Campaign Multiplier: *{campaign_multiplier:.2f}x*",
        f"Critical: *{len(crit)}* | Low Stock: *{len(low)}* | Overstock: *{len(over)}*",
    ]
    if crit:
        lines.append("\n*CRITICAL STOCKOUT (Segera PO):*")
        for x in crit[:8]:
            dos_str = f"{x['days_of_supply']}h" if x["days_of_supply"] is not None else "0h"
            lines.append(
                f"- [{x['warehouse']}] {x['sku']} ({x['brand']}) {x['name']}: "
                f"stok {x['current_stock']} | DOS {dos_str} | PO {x['recommended_order_qty']} {x['unit']} "
                f"({x['estimated_order_cost_rp']})"
            )
    if low:
        lines.append("\n*LOW STOCK (Di bawah ROP):*")
        for x in low[:8]:
            lines.append(
                f"- [{x['warehouse']}] {x['sku']} ({x['brand']}) {x['name']}: "
                f"stok {x['current_stock']} <= ROP {x['reorder_point']} | PO {x['recommended_order_qty']} {x['unit']}"
            )
    if over:
        lines.append(f"\n*OVERSTOCK / SLOW MOVER:* {len(over)} SKU (modal tertahan {rupiah(overstock_idr)})")
    lines.append(f"\nEstimasi Modal Kerja Restock: *{rupiah(total_restock_idr)}*")
    return "\n".join(lines)


def format_telegram_alert(
    items: Sequence[dict[str, Any]],
    as_of: str,
    campaign_multiplier: float = 1.0,
    total_restock_idr: float = 0.0,
    overstock_idr: float = 0.0,
) -> str:
    """Format concise Telegram-ready Markdown alert summary (**bold** syntax)."""
    return format_whatsapp_alert(items, as_of, campaign_multiplier, total_restock_idr, overstock_idr).replace(
        "*", "**"
    )


def format_whatsapp_restock_plan(
    drafts: Sequence[dict[str, Any]],
    as_of: str,
    campaign_multiplier: float = 1.0,
    grand_total_idr: float = 0.0,
) -> str:
    """Format WhatsApp-ready prioritized Purchase Order draft summary."""
    lines = [
        f"*[JURAGAN RESTOCK PO PLAN]* ({as_of})",
        f"Campaign Multiplier: *{campaign_multiplier:.2f}x* | Total PO: *{len(drafts)}*",
    ]
    if not drafts:
        lines.append("Semua stok aman — tidak ada draft PO yang diperlukan.")
    for d in drafts[:10]:
        brands = ", ".join(d["brands"])
        lines.append(
            f"- *{d['po_number']}* [{d['priority']}] {d['supplier']} -> {d['warehouse']} "
            f"({d['item_count']} SKU | {brands}): *{d['estimated_working_capital_rp']}*"
        )
    lines.append(f"\nTotal Estimasi Modal Kerja: *{rupiah(grand_total_idr)}*")
    return "\n".join(lines)


def format_telegram_restock_plan(
    drafts: Sequence[dict[str, Any]],
    as_of: str,
    campaign_multiplier: float = 1.0,
    grand_total_idr: float = 0.0,
) -> str:
    """Format Telegram-ready prioritized Purchase Order draft summary."""
    return format_whatsapp_restock_plan(drafts, as_of, campaign_multiplier, grand_total_idr).replace("*", "**")
