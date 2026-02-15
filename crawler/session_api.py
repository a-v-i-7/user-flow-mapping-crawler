from __future__ import annotations

import argparse
import json
import sqlite3
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


class SessionApiHandler(BaseHTTPRequestHandler):
    server_version = "CrawlerSessionAPI/0.1"

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._send_json({"ok": True})
            return

        if parsed.path not in {"/api/sessions", "/api/latest"}:
            self._send_json({"error": "not found"}, status=404)
            return

        query = parse_qs(parsed.query)
        db_path = (query.get("db") or ["crawler.db"])[0]
        site = (query.get("site") or [None])[0]

        try:
            rows = fetch_sessions(db_path, site=site)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, status=400)
            return
        except Exception as exc:  # pragma: no cover
            self._send_json({"error": f"failed to query db: {exc}"}, status=500)
            return

        if parsed.path == "/api/latest":
            latest = rows[0] if rows else None
            self._send_json({"session": latest})
            return

        self._send_json({"sessions": rows})


def _normalize_db_path(db_path: str) -> Path:
    p = Path(db_path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    if not p.exists():
        raise FileNotFoundError(f"database not found: {p}")
    return p


def fetch_sessions(db_path: str, site: str | None = None) -> list[dict]:
    db_file = _normalize_db_path(db_path)
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        if site:
            rows = conn.execute(
                """
                SELECT id, site_id, status, pages_crawled, edges_discovered,
                       robots_txt_blocks, start_time, end_time, errors
                FROM crawl_sessions
                WHERE site_id = ?
                ORDER BY start_time DESC
                LIMIT 50
                """,
                (site,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, site_id, status, pages_crawled, edges_discovered,
                       robots_txt_blocks, start_time, end_time, errors
                FROM crawl_sessions
                ORDER BY start_time DESC
                LIMIT 50
                """
            ).fetchall()

        out = []
        for r in rows:
            out.append(
                {
                    "id": str(r["id"]),
                    "site_id": str(r["site_id"]),
                    "status": str(r["status"]),
                    "pages_crawled": int(r["pages_crawled"] or 0),
                    "edges_discovered": int(r["edges_discovered"] or 0),
                    "robots_txt_blocks": int(r["robots_txt_blocks"] or 0),
                    "start_time": r["start_time"],
                    "end_time": r["end_time"],
                    "errors": json.loads(r["errors"] or "[]"),
                }
            )
        return out
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Crawler session API")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host")
    parser.add_argument("--port", default=8787, type=int, help="Bind port")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), SessionApiHandler)
    print(f"Session API listening on http://{args.host}:{args.port}")
    print("Endpoints: /api/health, /api/latest?db=...&site=..., /api/sessions?db=...&site=...")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
