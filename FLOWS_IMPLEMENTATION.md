# Flow Implementation Documentation

## Objective
This project crawls a website and extracts meaningful user navigation flows from the discovered graph. The implementation focuses on:

- reducing noisy edges (global navigation and utility links),
- identifying practical sink-oriented journeys,
- ranking and deduplicating flows for UI use.

## Where Flow Logic Lives

- Crawl orchestration and graph build: `crawler/main.py`
- Transition scoring and graph pruning: `crawler/scorer.py`
- Flow extraction and ranking: `crawler/flow_extractor.py`
- Output payload assembly: `crawler/exporter.py`
- Output quality checks: `crawler/validator.py`

## End-to-End Pipeline

1. Crawl pages and transitions into SQLite.
2. Compute transition scores (`final_weight`) using coverage, depth progression, sitemap signal, region, and link type.
3. Suppress redundant global-nav edges during pruning.
4. Mark sink nodes in the pruned graph.
5. Extract constrained multi-path flows from entry nodes to sink nodes.
6. Rank, deduplicate, and backfill (type-graph fallback only when needed).
7. Export JSON for UI consumption.

## Crawl Constraints Relevant to Flows

Configured in `CrawlConfig` (`crawler/config.py`):

- `max_crawl_depth`: hard traversal depth from entry URL.
- `max_flow_depth`: maximum search depth during flow extraction.
- `flow_k_paths`: number of candidate paths explored per entry/sink pair.
- `min_flow_steps`: minimum flow length preference.

CLI overrides (`crawler/cli.py`):

- `--max-crawl-depth`
- `--max-flow-depth`

## Noise Reduction and Scoring

Implemented in `crawler/scorer.py`.

### Transition score inputs

- Coverage score: penalizes links that many pages point to.
- Depth score: rewards forward movement in depth.
- Sitemap score: boosts routes with sitemap priority.
- DOM region multiplier: de-prioritizes header/footer/sidebar relative to main content.
- Link type multiplier: boosts transactional/contextual, de-prioritizes utility.

### Global navigation suppression

Global-nav signatures are detected from transition patterns:

- candidate regions: header/footer/sidebar,
- candidate link types: navigational/utility,
- high source-page coverage threshold (`global_nav_coverage_threshold`).

Effects:

- score down-weighting via `global_nav_weight_multiplier`,
- pruning-time suppression to keep limited edges per signature (`global_nav_max_edges_per_signature`).

## Sink Node Strategy

Implemented in `mark_sink_nodes` in `crawler/flow_extractor.py`.

Sink selection priorities:

- terminal intent types: `checkout`, `contact`, `payment`, `delivery`,
- non-auth forms with low outgoing or higher inbound evidence,
- structural sinks (out-degree zero, with type guards).

Auth forms (`/login`, `/signin`, etc.) are explicitly prevented from dominating sink selection.

## Path Extraction Strategy

Implemented in `_k_shortest_paths` in `crawler/flow_extractor.py`.

### Core approach

- constrained best-first search from entry to sink,
- cost based on inverse edge weight plus penalties for low-quality progression,
- bounded expansions for runtime control.

### Path constraints

- no node revisit (cycle guard),
- no page-type revisit (prevents patterns like `product_detail -> category -> product_detail`),
- depth limit (`max_flow_depth`),
- minimum edge count preference (`min_flow_steps - 1`).

## Flow Construction and Quality Ranking

Implemented in `_build_flow` and `_flow_quality_score` in `crawler/flow_extractor.py`.

Each flow includes:

- `flow_id`, `strategy`,
- `node_ids`, `type_sequence`,
- `flow_string` (readable representation),
- `steps` (URL, page type, depth),
- `avg_weight`,
- `quality_score`,
- `depth_profile`.

Ranking favors:

- stronger edge confidence,
- meaningful length,
- terminal intent completion.

Penalizes:

- repeated structure,
- high ratio of `other` page types.

## Deduplication

Implemented in `_deduplicate` in `crawler/flow_extractor.py`.

Flows are deduplicated using:

- identical `flow_string`,
- high node overlap,
- equivalent type signatures (fallback path).

This removes near-duplicates while retaining diverse journeys.

## Fallback Behavior

If too few concrete flows are found:

- template-based flows are added first,
- type-graph synthetic flows are added only as fallback.

An inferred ecommerce flow can be injected when discoverable from type graph patterns.

## Output Contract (Flow-Related)

Produced in `crawler/exporter.py`:

- `flows`: detailed flow objects for UI rendering.
- `user_flow_strings`: unique readable flow strings.
- `user_flow_strings_simple`: compact type-graph strings.
- `validation_warnings`: checks from `crawler/validator.py`.

## Validation Rules

`crawler/validator.py` currently checks:

- consecutive identical templates in a flow,
- entry type sanity,
- large negative depth jumps,
- at least one transactional/form sink reach (when applicable),
- homepage not marked as sink.

## Tuning Guide

When flows are too shallow/noisy:

- increase `min_flow_steps`,
- reduce `global_nav_weight_multiplier`,
- tighten `pruning_threshold`,
- increase `max_flow_depth` moderately.

When flows are too sparse:

- decrease `min_flow_steps`,
- relax `pruning_threshold`,
- increase `flow_k_paths`.

## Verification Commands

Run tests:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Re-run analysis on latest session:

```bash
.venv/bin/crawl https://example.com --db crawler.db --config config.json --analyze-only --output output.json
```

## Known Limits

- Global-nav detection can be conservative for complex mega-menu sites.
- Heavy anti-bot or interstitial behavior can bias observed journeys.
- Domain-specific intent signals are still heuristic, not learned.
