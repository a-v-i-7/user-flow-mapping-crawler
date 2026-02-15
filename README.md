# Crawler MVP - Web Crawler & Flow Extractor

Crawls websites and extracts user navigation flows (e.g. homepage -> category -> product -> cart). Outputs a structured JSON of discovered pages, edges, and user flows.

## Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) (package manager)
- Google Chrome (used by Playwright for browser automation)

## Setup

```bash
# Clone the repo
git clone <repo-url> && cd crawler

# Install dependencies
uv sync

# Install Playwright browsers
uv run playwright install chromium

# (Optional) Copy and fill in env vars for Google Sign-In support
cp .env.example .env
```

## Usage

### Basic crawl

```bash
uv run crawl https://books.toscrape.com --output books.json
```

### With custom config

```bash
uv run crawl https://example.com --config config.json --output output.json
```

### CLI options

| Flag | Default | Description |
|------|---------|-------------|
| `url` (positional) | required | Root URL to crawl |
| `--db` | `crawler.db` | SQLite database path |
| `--config` | `None` | JSON config file (see `config.json` for example) |
| `--output` | `crawl-output.json` | Output JSON path |
| `--workers` | `1` | Concurrent page fetch workers |
| `--max-crawl-depth` | `6` | Maximum crawl depth from entry URL |
| `--max-flow-depth` | `10` | Maximum depth for extracted flow paths |
| `--quiet` | `false` | Suppress progress logs |
| `--resume` | `false` | Resume the latest session for this site |
| `--analyze-only` | `false` | Skip crawl, run scoring/flow/export on latest session |

### Session API (for UI)

```bash
# Start the API server
uv run crawl-session-api --port 8787

# Endpoints:
# GET /api/health
# GET /api/sessions?db=crawler.db&site=example.com
# GET /api/latest?db=crawler.db&site=example.com
```

### UI (Site Inspector)

```bash
cd ui
npm install
npm run dev
```

## Configuration

See `config.json` for an example. Key settings:

| Setting | Default | Description |
|---------|---------|-------------|
| `max_pages` | 500 | Maximum pages to crawl |
| `max_crawl_depth` | 6 | Maximum link depth |
| `crawl_delay_ms` | 1500 | Delay between page fetches (ms) |
| `headed` | true | Run browser in headed mode |
| `num_workers` | 1 | Parallel browser workers |

## Running Tests

```bash
uv run pytest
```

## Project Structure

```
crawler/
  cli.py            # CLI entry point
  main.py           # Pipeline orchestration
  config.py         # CrawlConfig dataclass
  browser.py        # Playwright browser management
  fetcher.py        # Page fetching logic
  db.py             # SQLite persistence
  scorer.py         # Page/edge scoring
  flow_extractor.py # User flow extraction
  exporter.py       # JSON output generation
  robots.py         # robots.txt parser
  sitemap.py        # Sitemap XML parser
  url_utils.py      # URL canonicalization & utilities
  validator.py      # Output validation
  auth.py           # Authentication helpers
  session_api.py    # HTTP API for session data
tests/              # Unit tests
ui/                 # React site inspector UI
config.json         # Example crawl configuration
```
