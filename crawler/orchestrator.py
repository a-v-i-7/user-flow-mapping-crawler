from __future__ import annotations

from crawler.main import run_pipeline


def run_crawl(site_url: str, db_conn, config) -> str:
    """Backward-compatible wrapper around the new pipeline."""
    session_id, _ = run_pipeline(site_url, db_conn, config)
    return session_id
