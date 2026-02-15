from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class CrawlConfig:
    # Crawl limits
    max_pages: int = 500
    max_crawl_depth: int = 6
    max_output_nodes: int = 200
    max_flow_depth: int = 10
    flow_k_paths: int = 3
    min_flow_steps: int = 4
    max_retries: int = 3

    # Timing
    crawl_delay_ms: int = 1500
    page_timeout_ms: int = 8000
    challenge_wait_ms: int = 15000

    # Browser/session
    headed: bool = True
    browser_channel: str = "chrome"
    use_google_signin: bool = False
    login_path: str = "/login"
    locale: str = "en-US"
    timezone_id: str = "Asia/Kolkata"
    user_agent: str = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )

    # DOM
    max_dom_size_bytes: int = 2_000_000

    # Scoring weights
    weight_coverage: float = 0.4
    weight_depth: float = 0.3
    weight_sitemap: float = 0.3

    # Pruning
    pruning_threshold: float = 0.3
    global_nav_coverage_threshold: float = 0.45
    global_nav_weight_multiplier: float = 0.2
    global_nav_max_edges_per_signature: int = 1

    # Circuit breaker + state
    max_consecutive_challenges: int = 5
    state_persist_interval: int = 50
    progress_every_pages: int = 10
    num_workers: int = 1

    # Output
    output_path: str = "crawl-output.json"
