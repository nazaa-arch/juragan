"""Command line: ``juragan seed | ask | mcp | eval | seed-inventory | import-skus | analyze | alerts | restock-plan | serve``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import anyio

from . import __version__


def _add_inventory_source_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--input", dest="input_file", default=None, help="import CSV/JSON SKU file before running")
    p.add_argument("--from-toko-db", action="store_true", help="load SKUs from --db (toko.db) instead of --inventory-db")
    p.add_argument("--seed-demo", action="store_true", help="seed synthetic multi-brand SKU catalog if inventory DB is empty")


def _add_forecast_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--alpha", type=float, default=0.3, help="EWMA smoothing alpha in (0, 1] (default: 0.3)")
    p.add_argument("--method", choices=["ewma", "sma", "blended"], default="ewma", help="velocity method (default: ewma)")
    p.add_argument("--service-level", type=float, default=0.95, help="cycle service level in [0.5, 1.0) (default: 0.95)")
    p.add_argument(
        "--campaign-multiplier",
        type=float,
        default=1.0,
        help="promo/payday/12.12 demand surge multiplier (default: 1.0)",
    )
    p.add_argument("--target-days", type=int, default=14, help="target days of cover for restock (default: 14)")
    p.add_argument("--overstock-days", type=float, default=60.0, help="DOS threshold for overstock (default: 60)")
    p.add_argument("--ordering-cost", type=float, default=50_000.0, help="EOQ ordering cost in IDR (default: 50000)")
    p.add_argument("--holding-rate", type=float, default=0.20, help="annual holding cost rate (default: 0.20)")


def _import_file_into_repo(repo: Any, input_file: str, fmt: str = "auto") -> dict[str, Any]:
    path = Path(input_file)
    chosen = fmt.lower()
    if chosen == "auto":
        chosen = "json" if path.suffix.lower() == ".json" else "csv"
    if chosen == "json":
        return repo.import_json(path)
    if chosen == "csv":
        return repo.import_csv(path)
    raise ValueError(f"Unsupported format: {fmt}")


def _load_skus_for_cli(args: argparse.Namespace) -> tuple[Any, list[Any], Any]:
    from .inventory_db import InventoryRepository, load_skus_from_toko_db

    repo = InventoryRepository(args.inventory_db)
    if getattr(args, "input_file", None):
        _import_file_into_repo(repo, args.input_file)
    if getattr(args, "from_toko_db", False):
        skus, as_of = load_skus_from_toko_db(args.db)
        return repo, skus, as_of
    if getattr(args, "seed_demo", False) and repo.sku_count() == 0:
        repo.seed_demo_inventory()
    skus = repo.load_skus()
    if not skus:
        raise SystemExit(
            f"No SKUs found in {args.inventory_db}. Use --input <file.csv|json>, --seed-demo, or --from-toko-db."
        )
    return repo, skus, None


def _build_forecast_config(args: argparse.Namespace) -> Any:
    from .inventory import ForecastConfig

    return ForecastConfig(
        ewma_alpha=args.alpha,
        velocity_method=args.method,
        service_level=args.service_level,
        live_campaign_multiplier=args.campaign_multiplier,
        target_days=args.target_days,
        overstock_days_threshold=args.overstock_days,
        ordering_cost_idr=args.ordering_cost,
        holding_cost_rate=args.holding_rate,
    )


def _print_analysis_table(result: dict[str, Any]) -> None:
    s = result["summary"]
    cfg = result["config"]
    print(
        f"JURAGAN Inventory Analysis ({result['as_of']}) | "
        f"SKUs: {s['total_skus']} | Method: {cfg['velocity_method']} | "
        f"Multiplier: {cfg['live_campaign_multiplier']:.2f}x | Service Level: {cfg['service_level']:.0%}"
    )
    sc = s["status_counts"]
    print(
        f"Status: CRITICAL={sc['CRITICAL_STOCKOUT']} | LOW={sc['LOW_STOCK']} | "
        f"OVERSTOCK={sc['OVERSTOCK_SLOW_MOVER']} | HEALTHY={sc['HEALTHY']}"
    )
    print(
        f"Inventory Value: {s['total_inventory_value_rp']} | "
        f"Overstock Tied Capital: {s['overstock_capital_tied_rp']}"
    )
    print("-" * 108)
    print(
        f"{'SKU':<12} {'WH':<7} {'BRAND':<22} {'STATUS':<20} {'ABC':<4} "
        f"{'STK':>5} {'VEL/d':>6} {'ROP':>6} {'DOS':>5} {'PO':>5}"
    )
    print("-" * 108)
    for it in result["items"]:
        dos_str = f"{it['days_of_supply']:.1f}" if it["days_of_supply"] is not None else "inf"
        print(
            f"{it['sku']:<12} {it['warehouse']:<7} {it['brand'][:22]:<22} {it['stock_status']:<20} "
            f"{it['abc_xyz_class']:<4} {it['current_stock']:>5} {it['effective_daily_velocity']:>6.1f} "
            f"{it['reorder_point']:>6.1f} {dos_str:>5} {it['recommended_order_qty']:>5}"
        )


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import logging

    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser(
        prog="juragan",
        description="JURAGAN - Indonesian e-commerce/retail SKU inventory intelligence, ROP/EOQ planner & MCP agent",
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--db", default="data/toko.db", help="path to toko.db (MCP store database)")
    ap.add_argument("--inventory-db", default="data/inventory.db", help="path to inventory.db (SQLite inventory store)")
    ap.add_argument("--reports", default="reports", help="reports output directory")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # Legacy / MCP Agent commands
    sub.add_parser("seed", help="buat ulang database toko sintetis (toko.db)")

    a = sub.add_parser("ask", help="tanya agen MCP")
    a.add_argument("question")
    a.add_argument("--provider", default="local", choices=["local", "claude", "ollama"])
    a.add_argument("--transport", default="inprocess", choices=["inprocess", "stdio"])
    a.add_argument("--json", action="store_true", help="cetak hasil lengkap + jejak tool sebagai JSON")

    sub.add_parser("mcp", help="jalankan MCP server (stdio)")

    e = sub.add_parser("eval", help="jalankan evaluasi")
    e.add_argument("--provider", default="local", choices=["local", "claude", "ollama"])
    e.add_argument("--strict", action="store_true", help="exit 1 jika ada tugas gagal")
    e.add_argument("--out", default="eval/results")

    # Expert Inventory Intelligence commands
    si = sub.add_parser("seed-inventory", help="seed synthetic Indonesian multi-brand e-commerce SKU catalog")
    si.add_argument("--days", type=int, default=30, help="days of synthetic sales history (default: 30)")
    si.add_argument("--seed", type=int, default=20261212, help="RNG seed (default: 20261212)")
    si.add_argument("--json", action="store_true", help="output JSON")

    imp = sub.add_parser("import-skus", help="import CSV or JSON SKU & sales-velocity file into SQLite")
    imp.add_argument("file", help="path to CSV or JSON file")
    imp.add_argument("--format", dest="fmt", choices=["auto", "csv", "json"], default="auto")
    imp.add_argument("--json", action="store_true", help="output JSON")

    an = sub.add_parser("analyze", help="run EWMA/SMA velocity, Safety Stock, ROP, DOS, EOQ, and ABC-XYZ analysis")
    _add_inventory_source_args(an)
    _add_forecast_args(an)
    an.add_argument("--brand", default=None)
    an.add_argument("--warehouse", default=None)
    an.add_argument("--json", action="store_true", help="output full JSON")

    al = sub.add_parser("alerts", help="generate multi-brand SKU alerts (WhatsApp/Telegram/JSON)")
    _add_inventory_source_args(al)
    _add_forecast_args(al)
    al.add_argument("--brand", default=None)
    al.add_argument("--warehouse", default=None)
    al.add_argument("--status", default=None, choices=["CRITICAL_STOCKOUT", "LOW_STOCK", "OVERSTOCK_SLOW_MOVER", "HEALTHY"])
    al.add_argument("--include-healthy", action="store_true")
    al.add_argument("--format", dest="fmt", choices=["whatsapp", "telegram", "json"], default="whatsapp")

    rp = sub.add_parser("restock-plan", help="generate prioritized Purchase Order (PO) drafts with working capital (IDR)")
    _add_inventory_source_args(rp)
    _add_forecast_args(rp)
    rp.add_argument("--brand", default=None)
    rp.add_argument("--warehouse", default=None)
    rp.add_argument("--supplier", default=None)
    rp.add_argument("--save-po", action="store_true", help="save generated PO drafts into SQLite")
    rp.add_argument("--format", dest="fmt", choices=["whatsapp", "telegram", "json"], default="whatsapp")

    sv = sub.add_parser("serve", help="run FastAPI Inventory Intelligence REST API server")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--auto-seed", action="store_true", help="auto-seed synthetic multi-brand catalog if DB is empty")

    args = ap.parse_args(argv)

    if args.cmd == "seed":
        from .data import build_database

        print(f"Database dibuat: {build_database(args.db)}")
    elif args.cmd == "mcp":
        from .mcp_server import main as serve

        serve(["--db", args.db, "--reports", args.reports])
    elif args.cmd == "ask":
        from .agent import ask

        res = anyio.run(
            lambda: ask(
                args.question,
                args.provider,
                db=args.db,
                reports=args.reports,
                transport=args.transport,
            )
        )
        if args.json:
            print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(res.answer)
            tools = ", ".join(tc.name for tc in res.tool_calls) or "-"
            print(f"\n[{res.provider} | tools: {tools} | {res.latency_ms:.0f} ms]")
    elif args.cmd == "eval":
        from .evaluate import run_eval

        summary = anyio.run(lambda: run_eval(args.provider, db=args.db, out_dir=args.out))
        if args.strict and summary["failed"]:
            sys.exit(1)
    elif args.cmd == "seed-inventory":
        from .inventory_db import InventoryRepository

        repo = InventoryRepository(args.inventory_db)
        res = repo.seed_demo_inventory(seed=args.seed, days=args.days)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Seeded {res['seeded_skus']} synthetic multi-brand SKUs into {res['db_path']} (as_of={res['as_of']})")
    elif args.cmd == "import-skus":
        from .inventory_db import InventoryRepository

        repo = InventoryRepository(args.inventory_db)
        res = _import_file_into_repo(repo, args.file, fmt=args.fmt)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Imported {res['rows_imported']} rows ({res['mode']}) into {args.inventory_db}")
    elif args.cmd == "analyze":
        from .inventory import InventoryIntelligenceEngine

        _, skus, as_of = _load_skus_for_cli(args)
        if args.brand:
            skus = [x for x in skus if x.brand.lower() == args.brand.strip().lower()]
        if args.warehouse:
            skus = [x for x in skus if x.warehouse.lower() == args.warehouse.strip().lower()]
        engine = InventoryIntelligenceEngine()
        res = engine.analyze(skus, config=_build_forecast_config(args), as_of=as_of)
        res.pop("_raw_items", None)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            _print_analysis_table(res)
    elif args.cmd == "alerts":
        from .inventory import InventoryIntelligenceEngine

        _, skus, as_of = _load_skus_for_cli(args)
        engine = InventoryIntelligenceEngine()
        analysis = engine.analyze(skus, config=_build_forecast_config(args), as_of=as_of)
        alerts = engine.build_alerts(
            analysis,
            brand=args.brand,
            warehouse=args.warehouse,
            status=args.status,
            include_healthy=args.include_healthy,
        )
        if args.fmt == "json":
            print(json.dumps(alerts, ensure_ascii=False, indent=2))
        elif args.fmt == "telegram":
            print(alerts["telegram_summary"])
        else:
            print(alerts["whatsapp_summary"])
    elif args.cmd == "restock-plan":
        from .inventory import InventoryIntelligenceEngine

        repo, skus, as_of = _load_skus_for_cli(args)
        engine = InventoryIntelligenceEngine()
        analysis = engine.analyze(skus, config=_build_forecast_config(args), as_of=as_of)
        plan = engine.build_restock_plan(
            analysis,
            brand=args.brand,
            warehouse=args.warehouse,
            supplier=args.supplier,
        )
        if args.save_po:
            plan["saved_po_count"] = repo.save_po_drafts(plan)
        if args.fmt == "json":
            print(json.dumps(plan, ensure_ascii=False, indent=2))
        elif args.fmt == "telegram":
            print(plan["telegram_summary"])
        else:
            print(plan["whatsapp_summary"])
    elif args.cmd == "serve":
        import uvicorn

        from .api import create_app

        app = create_app(inventory_db=args.inventory_db, toko_db=args.db, auto_seed=args.auto_seed)
        uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
