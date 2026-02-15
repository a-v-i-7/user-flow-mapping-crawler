from __future__ import annotations

import heapq
import json
import logging
import pickle
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

from crawler.auth import sign_in_with_google
from crawler.browser import close_browser_session, create_browser_session, wait_for_challenge_resolution
from crawler.config import CrawlConfig
from crawler.db import (
    create_session,
    get_latest_session,
    get_session,
    insert_robot_block,
    load_state,
    mark_session_completed,
    mark_session_failed,
    mark_session_running,
    persist_state,
    upsert_page,
    upsert_transition,
)
from crawler.exporter import export_output_json
from crawler.fetcher import classify_link_region, classify_link_type, fetch_with_retry_verbose
from crawler.flow_extractor import extract_flows
from crawler.robots import parse_robots
from crawler.scorer import compute_noise_scores, prune_graph
from crawler.sitemap import SitemapEntry, parse_sitemaps
from crawler.url_utils import SpaRoutingRegistry, canonicalize, detect_spa_routing, detect_url_template

logger = logging.getLogger(__name__)


@dataclass(order=True)
class QueueItem:
    priority: float
    order: int
    url: str = field(compare=False)
    depth: int = field(compare=False, default=0)
    meta: dict = field(compare=False, default_factory=dict)


class CrawlQueue:
    def __init__(self) -> None:
        self._heap: list[QueueItem] = []
        self._order = 0

    def push(self, url: str, priority: float, depth: int = 0, meta: dict | None = None) -> None:
        self._order += 1
        heapq.heappush(
            self._heap,
            QueueItem(priority=priority, order=self._order, url=url, depth=depth, meta=meta or {}),
        )

    def pop(self) -> QueueItem:
        return heapq.heappop(self._heap)

    def empty(self) -> bool:
        return not self._heap

    def __len__(self) -> int:
        return len(self._heap)

    def urls(self) -> set[str]:
        return {item.url for item in self._heap}

    def dump(self) -> bytes:
        return pickle.dumps((self._heap, self._order))

    @classmethod
    def load(cls, payload: bytes) -> "CrawlQueue":
        q = cls()
        q._heap, q._order = pickle.loads(payload)
        return q


def _site_id(site_url: str) -> str:
    return urlparse(site_url).netloc.lower().removeprefix("www.")


def _seed_from_sitemap(
    queue: CrawlQueue,
    sitemap_entries: list[SitemapEntry],
    spa_registry: SpaRoutingRegistry,
) -> None:
    for entry in sitemap_entries:
        canonical = canonicalize(entry.loc, spa_registry=spa_registry)
        queue.push(
            canonical,
            priority=-(entry.priority * 10.0),
            depth=1,
            meta={"sitemap_priority": entry.priority, "sitemap_changefreq": entry.changefreq},
        )


def _resolve_homepage_gate(context, site_url: str, config: CrawlConfig) -> bool:
    page = context.new_page()
    try:
        page.goto(site_url, wait_until="domcontentloaded", timeout=config.page_timeout_ms)
        return wait_for_challenge_resolution(page, site_url, max_wait_ms=max(config.challenge_wait_ms, 20000))
    except Exception as exc:
        logger.warning("Initial homepage visit failed: %s", exc)
        return False
    finally:
        page.close()


def _initialize_state(
    site_url: str,
    config: CrawlConfig,
    robots_sitemaps: list[str],
    spa_registry: SpaRoutingRegistry,
) -> tuple[CrawlQueue, set[str]]:
    queue = CrawlQueue()
    visited: set[str] = set()

    sitemap_entries = parse_sitemaps(
        site_url,
        user_agent=config.user_agent,
        robots_sitemaps=robots_sitemaps,
    )
    logger.info("Sitemap entries found: %d", len(sitemap_entries))

    entry_url = canonicalize(site_url, spa_registry=spa_registry)
    queue.push(entry_url, priority=-100, depth=0, meta={"is_entry": True})
    _seed_from_sitemap(queue, sitemap_entries, spa_registry)
    return queue, visited


def _restore_or_init(
    conn,
    site_url: str,
    config: CrawlConfig,
    session_id: str | None,
    robots_sitemaps: list[str],
    spa_registry: SpaRoutingRegistry,
) -> tuple[str, CrawlQueue, set[str], int, int, int]:
    site = _site_id(site_url)

    if session_id:
        row = get_session(conn, session_id)
        if row is None:
            raise ValueError(f"Session not found for resume: {session_id}")
        q_blob, v_blob = load_state(conn, session_id)
        if q_blob and v_blob:
            mark_session_running(conn, session_id)
            queue = CrawlQueue.load(q_blob)
            visited = pickle.loads(v_blob)
            return (
                session_id,
                queue,
                visited,
                int(row["pages_crawled"] or 0),
                int(row["edges_discovered"] or 0),
                int(row["robots_txt_blocks"] or 0),
            )

    new_session = create_session(conn, site, config)
    queue, visited = _initialize_state(site_url, config, robots_sitemaps, spa_registry)
    return new_session, queue, visited, 0, 0, 0


def _process_fetched_result(
    conn,
    *,
    site: str,
    session_id: str,
    queue: CrawlQueue,
    visited: set[str],
    discovered_urls: set[str],
    spa_registry: SpaRoutingRegistry,
    seen_for_spa: list[str],
    url: str,
    depth: int,
    meta: dict,
    result,
    config: CrawlConfig,
) -> int:
    seen_for_spa.append(result.url)
    if len(seen_for_spa) <= 10 and detect_spa_routing(seen_for_spa):
        spa_registry.mark_hash_routing(site)

    from_page_id = upsert_page(
        conn,
        site_id=site,
        session_id=session_id,
        url_canonical=url,
        url_original=result.url,
        url_template=detect_url_template(url),
        title=result.title,
        content_hash=result.content_hash,
        dom_html=result.dom,
        depth=depth,
        is_entry_point=bool(meta.get("is_entry")),
        sitemap_priority=meta.get("sitemap_priority"),
        sitemap_changefreq=meta.get("sitemap_changefreq"),
        http_status=result.http_status,
        content_type=result.content_type,
        response_time_ms=result.response_time_ms,
    )

    edges_added = 0
    for link in result.links:
        next_depth = depth + 1
        if next_depth > config.max_crawl_depth:
            continue

        canonical_url = canonicalize(link.href, spa_registry=spa_registry)
        if _site_id(canonical_url) != site:
            continue

        if canonical_url not in discovered_urls:
            discovered_urls.add(canonical_url)
            queue.push(
                canonical_url,
                # Min-heap: lower values pop first. Use shallower depth as higher priority.
                priority=next_depth,
                depth=next_depth,
            )

        to_page_id = upsert_page(
            conn,
            site_id=site,
            session_id=session_id,
            url_canonical=canonical_url,
            url_original=canonical_url,
            url_template=detect_url_template(canonical_url),
            title="",
            content_hash=None,
            dom_html="",
            depth=next_depth,
            is_entry_point=False,
            sitemap_priority=None,
            sitemap_changefreq=None,
            http_status=0,
            content_type="text/html",
            response_time_ms=None,
        )

        upsert_transition(
            conn,
            from_page_id=from_page_id,
            to_page_id=to_page_id,
            anchor_text=link.text,
            dom_region=classify_link_region(link),
            visual_position=json.dumps(link.position),
            link_type=classify_link_type(link.text),
        )
        edges_added += 1

    visited.add(url)
    return edges_added


def _log_progress(config: CrawlConfig, pages_crawled: int, edges_discovered: int, queue: CrawlQueue, visited: set[str]) -> None:
    if pages_crawled == 1 or pages_crawled % config.progress_every_pages == 0:
        logger.info(
            "Progress pages=%d/%d edges=%d queue=%d visited=%d workers=%d",
            pages_crawled,
            config.max_pages,
            edges_discovered,
            len(queue),
            len(visited),
            max(1, config.num_workers),
        )


def _persist_checkpoint(
    conn,
    session_id: str,
    pages_crawled: int,
    edges_discovered: int,
    robots_blocks: int,
    queue: CrawlQueue,
    visited: set[str],
) -> None:
    persist_state(
        conn,
        session_id,
        pages_crawled,
        edges_discovered,
        robots_blocks,
        queue.dump(),
        pickle.dumps(visited),
    )


def _run_crawl_single(
    conn,
    context,
    *,
    site: str,
    session_id: str,
    queue: CrawlQueue,
    visited: set[str],
    robots,
    crawl_delay_ms: int,
    config: CrawlConfig,
) -> tuple[int, int, int]:
    pages_crawled = 0
    edges_discovered = 0
    robots_blocks = 0
    seen_for_spa: list[str] = []
    spa_registry = SpaRoutingRegistry()
    discovered_urls = set(visited) | queue.urls()
    consecutive_challenges = 0

    while pages_crawled < config.max_pages and not queue.empty():
        item = queue.pop()
        url, depth, meta = item.url, item.depth, item.meta

        if url in visited:
            continue
        if depth > config.max_crawl_depth:
            visited.add(url)
            continue

        if not robots.is_allowed(config.user_agent, url):
            insert_robot_block(conn, site, url, "robots.txt")
            robots_blocks += 1
            visited.add(url)
            continue

        time.sleep(crawl_delay_ms / 1000.0)
        result, saw_challenge = fetch_with_retry_verbose(context, url, config)

        if saw_challenge:
            consecutive_challenges += 1
            logger.warning(
                "Challenge page detected (%d/%d) on %s",
                consecutive_challenges,
                config.max_consecutive_challenges,
                url,
            )
            if consecutive_challenges >= config.max_consecutive_challenges:
                logger.error("Circuit breaker open: too many consecutive challenge pages")
                break
        else:
            consecutive_challenges = 0

        if result is None:
            visited.add(url)
            continue

        edges_discovered += _process_fetched_result(
            conn,
            site=site,
            session_id=session_id,
            queue=queue,
            visited=visited,
            discovered_urls=discovered_urls,
            spa_registry=spa_registry,
            seen_for_spa=seen_for_spa,
            url=url,
            depth=depth,
            meta=meta,
            result=result,
            config=config,
        )

        pages_crawled += 1
        _log_progress(config, pages_crawled, edges_discovered, queue, visited)

        if pages_crawled % config.state_persist_interval == 0:
            _persist_checkpoint(conn, session_id, pages_crawled, edges_discovered, robots_blocks, queue, visited)

    return pages_crawled, edges_discovered, robots_blocks


def _run_crawl_threaded(
    conn,
    *,
    site: str,
    session_id: str,
    queue: CrawlQueue,
    visited: set[str],
    robots,
    crawl_delay_ms: int,
    config: CrawlConfig,
    storage_state: dict | None,
) -> tuple[int, int, int]:
    pages_crawled = 0
    edges_discovered = 0
    robots_blocks = 0
    seen_for_spa: list[str] = []
    spa_registry = SpaRoutingRegistry()
    discovered_urls = set(visited) | queue.urls()
    in_progress: set[str] = set()
    consecutive_challenges = 0

    worker_count = max(1, int(config.num_workers))

    def fetch_task(url: str):
        session = create_browser_session(config, storage_state=storage_state)
        try:
            if crawl_delay_ms > 0:
                time.sleep(crawl_delay_ms / 1000.0)
            return fetch_with_retry_verbose(session.context, url, config)
        finally:
            close_browser_session(session)

    in_flight: dict[Future, QueueItem] = {}
    circuit_open = False

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        while pages_crawled < config.max_pages and (not queue.empty() or in_flight):
            while (
                len(in_flight) < worker_count
                and pages_crawled + len(in_flight) < config.max_pages
                and not queue.empty()
            ):
                item = queue.pop()
                url = item.url

                if url in visited or url in in_progress:
                    continue
                if item.depth > config.max_crawl_depth:
                    visited.add(url)
                    continue

                if not robots.is_allowed(config.user_agent, url):
                    insert_robot_block(conn, site, url, "robots.txt")
                    robots_blocks += 1
                    visited.add(url)
                    continue

                in_progress.add(url)
                future = executor.submit(fetch_task, url)
                in_flight[future] = item

            if not in_flight:
                break

            done, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)

            for future in done:
                item = in_flight.pop(future)
                url, depth, meta = item.url, item.depth, item.meta
                in_progress.discard(url)

                try:
                    result, saw_challenge = future.result()
                except Exception as exc:
                    logger.warning("Worker fetch error for %s: %s", url, exc)
                    visited.add(url)
                    continue

                if saw_challenge:
                    consecutive_challenges += 1
                    logger.warning(
                        "Challenge page detected (%d/%d) on %s",
                        consecutive_challenges,
                        config.max_consecutive_challenges,
                        url,
                    )
                    if consecutive_challenges >= config.max_consecutive_challenges:
                        logger.error("Circuit breaker open: too many consecutive challenge pages")
                        circuit_open = True
                else:
                    consecutive_challenges = 0

                if result is None:
                    visited.add(url)
                    continue

                edges_discovered += _process_fetched_result(
                    conn,
                    site=site,
                    session_id=session_id,
                    queue=queue,
                    visited=visited,
                    discovered_urls=discovered_urls,
                    spa_registry=spa_registry,
                    seen_for_spa=seen_for_spa,
                    url=url,
                    depth=depth,
                    meta=meta,
                    result=result,
                    config=config,
                )

                pages_crawled += 1
                _log_progress(config, pages_crawled, edges_discovered, queue, visited)

                if pages_crawled % config.state_persist_interval == 0:
                    _persist_checkpoint(
                        conn,
                        session_id,
                        pages_crawled,
                        edges_discovered,
                        robots_blocks,
                        queue,
                        visited,
                    )

            if circuit_open:
                for future in list(in_flight.keys()):
                    future.cancel()
                in_flight.clear()
                break

    return pages_crawled, edges_discovered, robots_blocks


def run_crawl(
    site_url: str,
    conn,
    context,
    config: CrawlConfig,
    resume_session_id: str | None = None,
    storage_state: dict | None = None,
) -> str:
    site = _site_id(site_url)

    robots = parse_robots(site_url, user_agent=config.user_agent)
    crawl_delay_ms = int((robots.crawl_delay_s or 0) * 1000) or config.crawl_delay_ms

    (
        session_id,
        queue,
        visited,
        start_pages,
        start_edges,
        start_robots,
    ) = _restore_or_init(
        conn,
        site_url,
        config,
        resume_session_id,
        robots.sitemap_urls,
        SpaRoutingRegistry(),
    )

    logger.info(
        "Crawl session=%s started pages=%d edges=%d queue=%d visited=%d delay=%dms workers=%d",
        session_id,
        start_pages,
        start_edges,
        len(queue),
        len(visited),
        crawl_delay_ms,
        max(1, config.num_workers),
    )

    try:
        if max(1, config.num_workers) > 1:
            pages_crawled, edges_discovered, robots_blocks = _run_crawl_threaded(
                conn,
                site=site,
                session_id=session_id,
                queue=queue,
                visited=visited,
                robots=robots,
                crawl_delay_ms=crawl_delay_ms,
                config=config,
                storage_state=storage_state,
            )
        else:
            pages_crawled, edges_discovered, robots_blocks = _run_crawl_single(
                conn,
                context,
                site=site,
                session_id=session_id,
                queue=queue,
                visited=visited,
                robots=robots,
                crawl_delay_ms=crawl_delay_ms,
                config=config,
            )

        pages_crawled += start_pages
        edges_discovered += start_edges
        robots_blocks += start_robots

        _persist_checkpoint(conn, session_id, pages_crawled, edges_discovered, robots_blocks, queue, visited)
        mark_session_completed(conn, session_id)
        conn.commit()
        logger.info("Crawl complete session=%s pages=%d edges=%d", session_id, pages_crawled, edges_discovered)
        return session_id
    except BaseException as exc:
        error_msg = "Interrupted by user" if isinstance(exc, KeyboardInterrupt) else str(exc)
        mark_session_failed(conn, session_id, error_msg)
        conn.commit()
        raise


def run_pipeline(
    site_url: str,
    conn,
    config: CrawlConfig,
    *,
    resume: bool = False,
    analyze_only: bool = False,
    output_path: str | None = None,
) -> tuple[str, dict]:
    site = _site_id(site_url)
    session_row = get_latest_session(conn, site)
    session_id = str(session_row["id"]) if (session_row and resume) else None

    if analyze_only:
        if not session_row:
            raise ValueError("No existing session found for analyze-only")
        session_id = str(session_row["id"])
        compute_noise_scores(conn, session_id, config)
        pruned = prune_graph(conn, session_id, config)
        flows = extract_flows(conn, session_id, pruned, config)
        payload = export_output_json(conn, session_id, pruned, flows, output_path or config.output_path)
        return session_id, payload

    browser_session = create_browser_session(config)
    try:
        if not _resolve_homepage_gate(browser_session.context, site_url, config):
            raise RuntimeError("Unable to load homepage beyond challenge/interstitial")

        if config.use_google_signin:
            login_url = urljoin(site_url.rstrip("/") + "/", config.login_path.lstrip("/"))
            sign_in_with_google(browser_session.context, login_url, site)

        storage_state = browser_session.context.storage_state() if config.num_workers > 1 else None

        session_id = run_crawl(
            site_url,
            conn,
            browser_session.context,
            config,
            resume_session_id=session_id,
            storage_state=storage_state,
        )

        compute_noise_scores(conn, session_id, config)
        pruned = prune_graph(conn, session_id, config)
        flows = extract_flows(conn, session_id, pruned, config)
        payload = export_output_json(conn, session_id, pruned, flows, output_path or config.output_path)
        return session_id, payload
    finally:
        close_browser_session(browser_session)
