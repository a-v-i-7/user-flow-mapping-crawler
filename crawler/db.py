from __future__ import annotations

import json
import sqlite3
import uuid
import zlib
from dataclasses import asdict
from datetime import datetime, timezone

from crawler.config import CrawlConfig
from crawler.url_utils import detect_page_type

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS crawl_sessions (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT,
    pages_crawled INTEGER DEFAULT 0,
    edges_discovered INTEGER DEFAULT 0,
    robots_txt_blocks INTEGER DEFAULT 0,
    errors TEXT DEFAULT '[]',
    status TEXT DEFAULT 'running',
    queue_snapshot BLOB,
    visited_snapshot BLOB,
    config TEXT
);

CREATE TABLE IF NOT EXISTS pages (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    crawl_session_id TEXT NOT NULL,
    url_canonical TEXT NOT NULL,
    url_original TEXT DEFAULT '[]',
    url_template TEXT,
    title TEXT,
    content_hash TEXT,
    dom_snapshot BLOB,
    page_type TEXT DEFAULT 'other',
    depth INTEGER DEFAULT 0,
    is_entry_point INTEGER DEFAULT 0,
    is_sink_node INTEGER DEFAULT 0,
    sitemap_priority REAL,
    sitemap_changefreq TEXT,
    discovered_at TEXT NOT NULL,
    http_status INTEGER,
    content_type TEXT,
    response_time_ms INTEGER,
    FOREIGN KEY (crawl_session_id) REFERENCES crawl_sessions(id)
);

CREATE INDEX IF NOT EXISTS idx_pages_site ON pages(site_id);
CREATE INDEX IF NOT EXISTS idx_pages_canonical ON pages(url_canonical);
CREATE INDEX IF NOT EXISTS idx_pages_content_hash ON pages(content_hash);
CREATE INDEX IF NOT EXISTS idx_pages_template ON pages(url_template);
CREATE INDEX IF NOT EXISTS idx_pages_type ON pages(page_type);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pages_session_canonical
ON pages(crawl_session_id, url_canonical);

CREATE TABLE IF NOT EXISTS transitions (
    id TEXT PRIMARY KEY,
    from_page_id TEXT NOT NULL,
    to_page_id TEXT NOT NULL,
    anchor_text TEXT,
    dom_region TEXT,
    visual_position TEXT,
    link_type TEXT,
    coverage_score REAL,
    depth_score REAL,
    region_multiplier REAL,
    type_multiplier REAL,
    final_weight REAL,
    score_breakdown TEXT,
    discovered_count INTEGER DEFAULT 1,
    FOREIGN KEY (from_page_id) REFERENCES pages(id),
    FOREIGN KEY (to_page_id) REFERENCES pages(id)
);

CREATE INDEX IF NOT EXISTS idx_transitions_from ON transitions(from_page_id);
CREATE INDEX IF NOT EXISTS idx_transitions_to ON transitions(to_page_id);
CREATE INDEX IF NOT EXISTS idx_transitions_weight ON transitions(final_weight);

CREATE TABLE IF NOT EXISTS url_templates (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    pattern TEXT NOT NULL,
    page_count INTEGER DEFAULT 0,
    sample_urls TEXT DEFAULT '[]',
    avg_depth REAL,
    dominant_page_type TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_url_templates_site_pattern
ON url_templates(site_id, pattern);

CREATE TABLE IF NOT EXISTS robots_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id TEXT NOT NULL,
    blocked_url TEXT NOT NULL,
    directive TEXT,
    timestamp TEXT NOT NULL
);
"""


def utc_now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def create_session(conn: sqlite3.Connection, site_id: str, config: CrawlConfig) -> str:
    session_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO crawl_sessions(id, site_id, start_time, status, config)
        VALUES (?, ?, ?, 'running', ?)
        """,
        (session_id, site_id, utc_now(), json.dumps(asdict(config))),
    )
    conn.commit()
    return session_id


def mark_session_completed(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute(
        "UPDATE crawl_sessions SET status='completed', end_time=? WHERE id=?",
        (utc_now(), session_id),
    )
    conn.commit()


def mark_session_failed(conn: sqlite3.Connection, session_id: str, error: str) -> None:
    row = conn.execute(
        "SELECT errors FROM crawl_sessions WHERE id=?",
        (session_id,),
    ).fetchone()
    errors = [] if row is None or not row["errors"] else json.loads(row["errors"])
    errors.append({"time": utc_now(), "error": error})
    conn.execute(
        "UPDATE crawl_sessions SET status='failed', end_time=?, errors=? WHERE id=?",
        (utc_now(), json.dumps(errors), session_id),
    )
    conn.commit()


def mark_session_running(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute(
        "UPDATE crawl_sessions SET status='running', end_time=NULL WHERE id=?",
        (session_id,),
    )
    conn.commit()


def persist_state(
    conn: sqlite3.Connection,
    session_id: str,
    pages_crawled: int,
    edges_discovered: int,
    robots_txt_blocks: int,
    queue_snapshot: bytes,
    visited_snapshot: bytes,
) -> None:
    conn.execute(
        """
        UPDATE crawl_sessions
        SET pages_crawled=?, edges_discovered=?, robots_txt_blocks=?,
            queue_snapshot=?, visited_snapshot=?
        WHERE id=?
        """,
        (
            pages_crawled,
            edges_discovered,
            robots_txt_blocks,
            queue_snapshot,
            visited_snapshot,
            session_id,
        ),
    )
    conn.commit()


def insert_robot_block(conn: sqlite3.Connection, site_id: str, blocked_url: str, directive: str | None = None) -> None:
    conn.execute(
        """
        INSERT INTO robots_log(site_id, blocked_url, directive, timestamp)
        VALUES (?, ?, ?, ?)
        """,
        (site_id, blocked_url, directive, utc_now()),
    )


def find_page_by_hash(
    conn: sqlite3.Connection,
    session_id: str,
    site_id: str,
    content_hash: str | None,
) -> sqlite3.Row | None:
    if not content_hash:
        return None
    return conn.execute(
        "SELECT * FROM pages WHERE crawl_session_id=? AND site_id=? AND content_hash=? LIMIT 1",
        (session_id, site_id, content_hash),
    ).fetchone()


def find_page_by_url(conn: sqlite3.Connection, session_id: str, url_canonical: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM pages WHERE crawl_session_id=? AND url_canonical=? LIMIT 1",
        (session_id, url_canonical),
    ).fetchone()


def upsert_page(
    conn: sqlite3.Connection,
    *,
    site_id: str,
    session_id: str,
    url_canonical: str,
    url_original: str,
    url_template: str | None,
    title: str,
    content_hash: str | None,
    dom_html: str,
    depth: int,
    is_entry_point: bool,
    sitemap_priority: float | None,
    sitemap_changefreq: str | None,
    http_status: int,
    content_type: str,
    response_time_ms: int | None,
) -> str:
    existing_by_url = find_page_by_url(conn, session_id, url_canonical)
    page_type = detect_page_type(url_canonical, title)

    if existing_by_url is not None:
        originals = json.loads(existing_by_url["url_original"] or "[]")
        if url_original and url_original not in originals:
            originals.append(url_original)
        existing_depth = int(existing_by_url["depth"] or 0)
        merged_depth = min(existing_depth, depth)

        should_upgrade = bool(dom_html) and int(existing_by_url["http_status"] or 0) == 0
        if should_upgrade:
            compressed = zlib.compress(dom_html.encode("utf-8", errors="ignore"))
            conn.execute(
                """
                UPDATE pages
                SET url_original=?, url_template=?, title=?, content_hash=?, dom_snapshot=?,
                    page_type=?, depth=?, is_entry_point=?, sitemap_priority=?, sitemap_changefreq=?,
                    http_status=?, content_type=?, response_time_ms=?
                WHERE id=?
                """,
                (
                    json.dumps(originals),
                    url_template,
                    title,
                    content_hash,
                    compressed,
                    page_type,
                    merged_depth,
                    int(existing_by_url["is_entry_point"] or 0) or int(is_entry_point),
                    sitemap_priority,
                    sitemap_changefreq,
                    http_status,
                    content_type,
                    response_time_ms,
                    existing_by_url["id"],
                ),
            )
            update_template_index(conn, site_id, url_template, page_type, url_canonical)
        elif url_original and url_original not in originals:
            conn.execute(
                "UPDATE pages SET url_original=?, depth=? WHERE id=?",
                (json.dumps(originals), merged_depth, existing_by_url["id"]),
            )
        elif merged_depth < existing_depth:
            conn.execute(
                "UPDATE pages SET depth=? WHERE id=?",
                (merged_depth, existing_by_url["id"]),
            )
        return str(existing_by_url["id"])

    existing = find_page_by_hash(conn, session_id, site_id, content_hash)

    if existing is not None:
        originals = json.loads(existing["url_original"] or "[]")
        if url_original not in originals:
            originals.append(url_original)
            conn.execute(
                "UPDATE pages SET url_original=? WHERE id=?",
                (json.dumps(originals), existing["id"]),
            )
        return str(existing["id"])

    page_id = str(uuid.uuid4())
    compressed = zlib.compress(dom_html.encode("utf-8", errors="ignore"))
    conn.execute(
        """
        INSERT INTO pages(
            id, site_id, crawl_session_id, url_canonical, url_original,
            url_template, title, content_hash, dom_snapshot, page_type,
            depth, is_entry_point, sitemap_priority, sitemap_changefreq,
            discovered_at, http_status, content_type, response_time_ms
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            page_id,
            site_id,
            session_id,
            url_canonical,
            json.dumps([url_original]),
            url_template,
            title,
            content_hash,
            compressed,
            page_type,
            depth,
            int(is_entry_point),
            sitemap_priority,
            sitemap_changefreq,
            utc_now(),
            http_status,
            content_type,
            response_time_ms,
        ),
    )
    update_template_index(conn, site_id, url_template, page_type, url_canonical)
    return page_id


def update_template_index(
    conn: sqlite3.Connection,
    site_id: str,
    url_template: str | None,
    page_type: str,
    sample_url: str,
) -> None:
    if not url_template:
        return

    row = conn.execute(
        "SELECT id, page_count, sample_urls FROM url_templates WHERE site_id=? AND pattern=?",
        (site_id, url_template),
    ).fetchone()

    if row is None:
        conn.execute(
            """
            INSERT INTO url_templates(id, site_id, pattern, page_count, sample_urls, dominant_page_type)
            VALUES (?, ?, ?, 1, ?, ?)
            """,
            (str(uuid.uuid4()), site_id, url_template, json.dumps([sample_url]), page_type),
        )
        return

    samples = json.loads(row["sample_urls"] or "[]")
    if sample_url not in samples and len(samples) < 5:
        samples.append(sample_url)
    conn.execute(
        """
        UPDATE url_templates
        SET page_count=?, sample_urls=?
        WHERE id=?
        """,
        (int(row["page_count"]) + 1, json.dumps(samples), row["id"]),
    )


def upsert_transition(
    conn: sqlite3.Connection,
    from_page_id: str,
    to_page_id: str,
    anchor_text: str,
    dom_region: str,
    visual_position: str,
    link_type: str,
) -> None:
    row = conn.execute(
        "SELECT id, discovered_count FROM transitions WHERE from_page_id=? AND to_page_id=?",
        (from_page_id, to_page_id),
    ).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO transitions(
                id, from_page_id, to_page_id, anchor_text, dom_region, visual_position, link_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                from_page_id,
                to_page_id,
                anchor_text,
                dom_region,
                visual_position,
                link_type,
            ),
        )
    else:
        conn.execute(
            "UPDATE transitions SET discovered_count=? WHERE id=?",
            (int(row["discovered_count"]) + 1, row["id"]),
        )


def get_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM crawl_sessions WHERE id=?", (session_id,)).fetchone()


def get_latest_session(conn: sqlite3.Connection, site_id: str | None = None) -> sqlite3.Row | None:
    if site_id:
        return conn.execute(
            "SELECT * FROM crawl_sessions WHERE site_id=? ORDER BY start_time DESC LIMIT 1",
            (site_id,),
        ).fetchone()
    return conn.execute("SELECT * FROM crawl_sessions ORDER BY start_time DESC LIMIT 1").fetchone()


def load_state(conn: sqlite3.Connection, session_id: str) -> tuple[bytes | None, bytes | None]:
    row = conn.execute(
        "SELECT queue_snapshot, visited_snapshot FROM crawl_sessions WHERE id=?",
        (session_id,),
    ).fetchone()
    if row is None:
        return None, None
    return row["queue_snapshot"], row["visited_snapshot"]


def get_pages_for_session(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM pages WHERE crawl_session_id=?",
        (session_id,),
    ).fetchall()


def get_transitions_for_session(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
            t.*,
            pf.depth AS from_depth,
            pt.depth AS to_depth,
            pt.sitemap_priority AS to_sitemap_priority,
            pf.url_template AS from_template,
            pt.url_template AS to_template,
            pf.page_type AS from_page_type,
            pt.page_type AS to_page_type
        FROM transitions t
        JOIN pages pf ON pf.id = t.from_page_id
        JOIN pages pt ON pt.id = t.to_page_id
        WHERE pf.crawl_session_id=?
          AND pt.crawl_session_id=?
        """,
        (session_id, session_id),
    ).fetchall()


def update_transition_scores(
    conn: sqlite3.Connection,
    transition_id: str,
    coverage_score: float,
    depth_score: float,
    region_multiplier: float,
    type_multiplier: float,
    final_weight: float,
    score_breakdown: str,
) -> None:
    conn.execute(
        """
        UPDATE transitions
        SET coverage_score=?,
            depth_score=?,
            region_multiplier=?,
            type_multiplier=?,
            final_weight=?,
            score_breakdown=?
        WHERE id=?
        """,
        (
            coverage_score,
            depth_score,
            region_multiplier,
            type_multiplier,
            final_weight,
            score_breakdown,
            transition_id,
        ),
    )


def clear_sink_nodes(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute(
        "UPDATE pages SET is_sink_node=0 WHERE crawl_session_id=?",
        (session_id,),
    )


def set_sink_nodes(conn: sqlite3.Connection, sink_page_ids: set[str]) -> None:
    if not sink_page_ids:
        return
    conn.executemany(
        "UPDATE pages SET is_sink_node=1 WHERE id=?",
        [(pid,) for pid in sink_page_ids],
    )


def get_entry_pages(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM pages WHERE crawl_session_id=? AND is_entry_point=1",
        (session_id,),
    ).fetchall()
    if rows:
        return rows
    # fallback: depth 0 pages
    return conn.execute(
        "SELECT * FROM pages WHERE crawl_session_id=? AND depth=0",
        (session_id,),
    ).fetchall()


def get_sink_pages(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM pages WHERE crawl_session_id=? AND is_sink_node=1",
        (session_id,),
    ).fetchall()


def get_page_type_summary(conn: sqlite3.Connection, session_id: str) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT page_type, COUNT(*) AS c
        FROM pages
        WHERE crawl_session_id=?
        GROUP BY page_type
        """,
        (session_id,),
    ).fetchall()
    return {str(row["page_type"]): int(row["c"]) for row in rows}


def get_site_templates(conn: sqlite3.Connection, site_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM url_templates WHERE site_id=? ORDER BY page_count DESC",
        (site_id,),
    ).fetchall()
