from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

CHALLENGE_TITLES = [
    "just a moment",
    "checking your browser",
    "attention required",
    "access denied",
    "security check",
    "verify you are human",
    "one more step",
]


@dataclass(slots=True)
class BrowserSession:
    playwright: object
    browser: object
    context: object


def create_browser_session(config, storage_state: dict | None = None) -> BrowserSession:
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    launch_kwargs = {
        "headless": not config.headed,
        "args": ["--window-size=1920,1080"],
    }
    if config.browser_channel:
        launch_kwargs["channel"] = config.browser_channel

    browser = pw.chromium.launch(**launch_kwargs)
    context_kwargs = {
        "viewport": {"width": 1920, "height": 1080},
        "user_agent": config.user_agent,
        "locale": config.locale,
        "timezone_id": config.timezone_id,
    }
    if storage_state:
        context_kwargs["storage_state"] = storage_state

    context = browser.new_context(
        **context_kwargs,
    )

    return BrowserSession(playwright=pw, browser=browser, context=context)


def close_browser_session(session: BrowserSession) -> None:
    try:
        session.context.close()
    finally:
        try:
            session.browser.close()
        finally:
            session.playwright.stop()


def is_challenge_page(page_data: dict | None) -> bool:
    if not page_data or not page_data.get("title"):
        return True

    title = str(page_data.get("title", "")).lower()
    if any(marker in title for marker in CHALLENGE_TITLES):
        return True

    dom = str(page_data.get("dom", ""))
    dom_lower = dom.lower()
    if len(dom) < 5000 and (
        "challenge" in dom_lower or "cf-" in dom_lower or "cloudflare" in dom_lower
    ):
        return True

    return False


def wait_for_challenge_resolution(page, url: str, max_wait_ms: int = 15000) -> bool:
    title = (page.title() or "").lower()
    has_marker = (
        any(marker in title for marker in CHALLENGE_TITLES)
        or page.query_selector("#challenge-running") is not None
        or page.query_selector(".cf-browser-verification") is not None
    )

    if not has_marker:
        return True

    logger.warning("Challenge detected for %s; waiting for resolution", url)
    try:
        page.wait_for_function(
            """() => {
                const t = (document.title || '').toLowerCase();
                return !t.includes('just a moment')
                    && !t.includes('checking your browser')
                    && !document.querySelector('#challenge-running');
            }""",
            timeout=max_wait_ms,
        )
        page.wait_for_timeout(2000)
        return True
    except Exception:
        logger.warning("Challenge did not resolve for %s", url)
        return False
