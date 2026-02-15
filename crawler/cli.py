from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from crawler.config import CrawlConfig
from crawler.db import connect
from crawler.main import run_pipeline


def load_config(config_path: str | None) -> CrawlConfig:
    if not config_path:
        return CrawlConfig()
    raw = json.loads(Path(config_path).read_text())
    return CrawlConfig(**raw)


def main() -> int:
    parser = argparse.ArgumentParser(description="Web Crawler & Flow Extractor MVP")
    parser.add_argument("url", help="Root URL to crawl, e.g. https://example.com")
    parser.add_argument("--db", default="crawler.db", help="SQLite DB path")
    parser.add_argument("--config", default=None, help="Optional JSON config override")
    parser.add_argument("--output", default=None, help="Output JSON path")
    parser.add_argument("--workers", type=int, default=None, help="Concurrent page fetch workers")
    parser.add_argument("--max-crawl-depth", type=int, default=None, help="Maximum crawl depth from entry URL")
    parser.add_argument("--max-flow-depth", type=int, default=None, help="Maximum depth for extracted flow paths")
    parser.add_argument("--quiet", action="store_true", help="Suppress progress logs")
    parser.add_argument("--resume", action="store_true", help="Resume the latest session for this site")
    parser.add_argument(
        "--analyze-only",
        action="store_true",
        help="Skip crawl and run scoring/flow/export on latest session",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    config = load_config(args.config)
    if args.workers is not None:
        config.num_workers = max(1, int(args.workers))
    if args.max_crawl_depth is not None:
        config.max_crawl_depth = max(0, int(args.max_crawl_depth))
    if args.max_flow_depth is not None:
        config.max_flow_depth = max(1, int(args.max_flow_depth))
    conn = connect(args.db)
    try:
        session_id, payload = run_pipeline(
            args.url,
            conn,
            config,
            resume=args.resume,
            analyze_only=args.analyze_only,
            output_path=args.output,
        )
        print(f"Pipeline completed. Session: {session_id}")
        print(f"Output: {args.output or config.output_path}")
        print(
            "Summary: pages={pages} edges={edges} flows={flows} warnings={warnings}".format(
                pages=payload.get("crawl_metadata", {}).get("pages_crawled", 0),
                edges=payload.get("crawl_metadata", {}).get("edges_discovered", 0),
                flows=len(payload.get("flows", [])),
                warnings=len(payload.get("validation_warnings", [])),
            )
        )
        flow_strings = payload.get("user_flow_strings_simple") or payload.get("user_flow_strings", [])
        if flow_strings:
            print("User flows:")
            for idx, flow in enumerate(flow_strings[:10], start=1):
                print(f"{idx}. {flow}")
        return 0
    except KeyboardInterrupt:
        print("Crawler interrupted by user.")
        return 130
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
