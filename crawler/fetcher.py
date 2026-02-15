from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass

from crawler.browser import is_challenge_page, wait_for_challenge_resolution

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class LinkData:
    href: str
    text: str
    region: str
    position: dict


@dataclass(slots=True)
class PageFetchResult:
    url: str
    title: str
    dom: str
    links: list[LinkData]
    content_type: str
    http_status: int
    response_time_ms: int | None
    content_hash: str


def _hash_main_content(dom_html: str) -> str:
    normalized = " ".join(dom_html.split())
    return hashlib.sha256(normalized.encode("utf-8", errors="ignore")).hexdigest()


def classify_link_region(link: LinkData) -> str:
    return link.region


def classify_link_type(anchor_text: str) -> str:
    txt = (anchor_text or "").strip().lower()
    if not txt:
        return "navigational"

    transactional_terms = ["buy", "checkout", "sign up", "book", "contact", "start free", "trial", "apply"]
    utility_terms = ["print", "share", "rss", "privacy", "terms", "cookie"]
    contextual_terms = ["learn more", "read more", "details", "explore", "see more", "view"]

    if any(term in txt for term in transactional_terms):
        return "transactional"
    if any(term in txt for term in utility_terms):
        return "utility"
    if any(term in txt for term in contextual_terms):
        return "contextual"
    return "navigational"


def fetch_page(context, url: str, config) -> tuple[PageFetchResult | None, bool]:
    page = context.new_page()
    start = time.perf_counter()
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=config.page_timeout_ms)
        if response is None:
            logger.info("No response: %s", url)
            return None, False

        content_type = response.headers.get("content-type", "")
        if "text/html" not in content_type.lower():
            logger.info("Skipping non-HTML: %s (%s)", url, content_type)
            return None, False

        resolved = wait_for_challenge_resolution(page, url, max_wait_ms=config.challenge_wait_ms)
        if not resolved:
            return None, True

        try:
            page.wait_for_selector(
                "main, article, [role='main'], #content, .content, .page-content",
                timeout=5000,
            )
        except Exception:
            page.wait_for_timeout(2000)

        title = page.title() or ""
        dom_html = page.content()

        if is_challenge_page({"title": title, "dom": dom_html}):
            logger.info("Challenge/interstitial page persisted for %s; skipping", url)
            return None, True

        dom_bytes = dom_html.encode("utf-8", errors="ignore")
        if len(dom_bytes) > config.max_dom_size_bytes:
            logger.info("DOM too large (%d bytes), truncating: %s", len(dom_bytes), url)
            dom_html = dom_bytes[: config.max_dom_size_bytes].decode("utf-8", errors="ignore")

        raw_links = page.evaluate(
            """
            () => {
                const links = [];
                const binaryExt = /\.(?:pdf|zip|rar|7z|gz|tar|xz|dmg|exe|apk|ipa|msi|deb|rpm|pkg|iso|bin|dll|so|dylib|doc|docx|xls|xlsx|ppt|pptx|csv|txt|xml|json|jpg|jpeg|png|gif|webp|svg|mp3|wav|ogg|mp4|mkv|mov|avi)$/i;
                document.querySelectorAll('a[href]').forEach(a => {
                    const href = a.href || '';
                    if (!href) return;
                    if (href.startsWith('javascript:') || href.startsWith('mailto:') ||
                        href.startsWith('tel:') || href.startsWith('data:')) return;
                    if (href.includes('/download/')) return;
                    const pathOnly = href.split('#')[0].split('?')[0];
                    if (binaryExt.test(pathOnly)) return;

                    const rect = a.getBoundingClientRect();
                    let region = 'main';
                    let el = a;
                    for (let i = 0; i < 6 && el; i++) {
                        const tag = (el.tagName || '').toUpperCase();
                        const cls = (el.className || '').toLowerCase();
                        const id = (el.id || '').toLowerCase();
                        if (tag === 'HEADER' || tag === 'NAV' || cls.includes('nav') ||
                            cls.includes('header') || cls.includes('menu') || id.includes('nav')) {
                            region = 'header';
                            break;
                        }
                        if (tag === 'FOOTER' || cls.includes('footer')) {
                            region = 'footer';
                            break;
                        }
                        if (tag === 'ASIDE' || cls.includes('sidebar')) {
                            region = 'sidebar';
                            break;
                        }
                        if (tag === 'MAIN' || tag === 'ARTICLE') {
                            region = 'main';
                            break;
                        }
                        el = el.parentElement;
                    }

                    links.push({
                        href,
                        text: (a.innerText || '').trim().slice(0, 200),
                        region,
                        position: {
                            x: Math.round(rect.x),
                            y: Math.round(rect.y),
                            above_fold: rect.y < window.innerHeight,
                        },
                    });
                });
                return links;
            }
            """
        )

        links = [
            LinkData(
                href=item.get("href", ""),
                text=item.get("text", ""),
                region=item.get("region", "main"),
                position=item.get("position", {}),
            )
            for item in raw_links
        ]

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return PageFetchResult(
            url=url,
            title=title,
            dom=dom_html,
            links=links,
            content_type=content_type,
            http_status=response.status,
            response_time_ms=elapsed_ms,
            content_hash=_hash_main_content(dom_html),
        ), False
    except Exception as exc:
        logger.info("Fetch error for %s: %s", url, exc)
        return None, False
    finally:
        page.close()


def fetch_with_retry(context, url: str, config) -> PageFetchResult | None:
    result, _ = fetch_with_retry_verbose(context, url, config)
    return result


def fetch_with_retry_verbose(context, url: str, config) -> tuple[PageFetchResult | None, bool]:
    saw_challenge = False
    for attempt in range(config.max_retries):
        result, challenge_hit = fetch_page(context, url, config)
        saw_challenge = saw_challenge or challenge_hit
        if result is not None:
            return result, saw_challenge

        wait_s = 2 ** attempt
        logger.info("Retry %d/%d for %s", attempt + 1, config.max_retries, url)
        time.sleep(wait_s)

    logger.info("All retries failed for %s", url)
    return None, saw_challenge
