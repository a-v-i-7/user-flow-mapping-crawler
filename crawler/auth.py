from __future__ import annotations

import logging
import os
from urllib.parse import urlparse

from crawler.browser import wait_for_challenge_resolution

logger = logging.getLogger(__name__)


def _load_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        return


def sign_in_with_google(context, site_login_url: str, site_domain: str) -> bool:
    """Best-effort sign-in. Falls back to manual completion when automated steps fail."""
    _load_env()

    email = os.getenv("GOOGLE_EMAIL")
    password = os.getenv("GOOGLE_PASSWORD")

    if not email or not password:
        logger.info("GOOGLE_EMAIL/GOOGLE_PASSWORD missing; skipping Google sign-in")
        return False

    page = context.new_page()
    try:
        page.goto(site_login_url, wait_until="domcontentloaded", timeout=20000)
        wait_for_challenge_resolution(page, site_login_url, max_wait_ms=20000)

        selectors = [
            'button:has-text("Sign in with Google")',
            'a:has-text("Sign in with Google")',
            'button:has-text("Continue with Google")',
            'a:has-text("Continue with Google")',
            '[data-provider="google"]',
            '.google-login-btn',
            '.social-login-google',
        ]

        clicked = False
        for selector in selectors:
            try:
                page.wait_for_selector(selector, timeout=2500)
                page.click(selector)
                clicked = True
                break
            except Exception:
                continue

        if not clicked:
            logger.warning("Could not find Google sign-in button on %s", site_login_url)
            return False

        page.wait_for_timeout(2000)

        # Popup or same-page flow.
        google_page = context.pages[-1] if len(context.pages) > 1 else page

        try:
            google_page.wait_for_selector('input[type="email"]', timeout=10000)
            google_page.fill('input[type="email"]', email)
            if google_page.locator("#identifierNext").count() > 0:
                google_page.click("#identifierNext")
            else:
                google_page.click('button:has-text("Next")')

            google_page.wait_for_selector('input[type="password"]', timeout=15000)
            google_page.wait_for_timeout(1200)
            google_page.fill('input[type="password"]', password)
            if google_page.locator("#passwordNext").count() > 0:
                google_page.click("#passwordNext")
            else:
                google_page.click('button:has-text("Next")')
        except Exception as exc:
            logger.warning("Automated credential entry did not complete: %s", exc)

        host = urlparse(site_domain if "//" in site_domain else f"https://{site_domain}").netloc
        try:
            page.wait_for_url(f"**{host}**", timeout=60000)
            page.wait_for_timeout(2000)
            logger.info("Google sign-in appears successful")
            return True
        except Exception:
            logger.warning(
                "Manual sign-in may be required. Complete it in the browser window, then press Enter in terminal."
            )
            input("Press Enter after completing sign-in manually... ")
            return True
    finally:
        try:
            page.close()
        except Exception:
            pass
