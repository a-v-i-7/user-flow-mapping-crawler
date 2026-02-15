from __future__ import annotations

import re
from datetime import date
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse, unquote

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "msclkid",
    "dclid",
    "ref",
    "source",
    "campaign_id",
    "_ga",
    "_gid",
    "_gl",
    "mc_cid",
    "mc_eid",
    "yclid",
    "twclid",
    "ttclid",
    "ssaid",
    "zanpid",
    "irclickid",
}

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-"
    r"[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)

INDEX_FILE_RE = re.compile(r"/(index\.(html?|php|asp|aspx))$", re.IGNORECASE)


class SpaRoutingRegistry:
    def __init__(self) -> None:
        self._domains: set[str] = set()

    def mark_hash_routing(self, domain: str) -> None:
        self._domains.add(domain.lower())

    def uses_hash_routing(self, domain: str) -> bool:
        return domain.lower() in self._domains


def _normalize_domain(netloc: str) -> str:
    host = netloc.lower().strip()
    if host.startswith("www."):
        host = host[4:]
    return host


def _normalize_path(path: str) -> str:
    if not path:
        return "/"
    decoded = unquote(path)
    decoded = INDEX_FILE_RE.sub("/", decoded)
    if len(decoded) > 1 and decoded.endswith("/"):
        decoded = decoded[:-1]
    return decoded or "/"


def canonicalize(url: str, spa_registry: SpaRoutingRegistry | None = None) -> str:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower() if parsed.scheme else "https"
    domain = _normalize_domain(parsed.netloc)
    path = _normalize_path(parsed.path)

    query_params = parse_qs(parsed.query, keep_blank_values=True)
    filtered = {
        k: v
        for k, v in query_params.items()
        if k.lower() not in TRACKING_PARAMS
    }
    encoded_query = urlencode(sorted(filtered.items()), doseq=True)

    fragment = ""
    if parsed.fragment and spa_registry and spa_registry.uses_hash_routing(domain):
        fragment = parsed.fragment

    return urlunparse((scheme, domain, path, "", encoded_query, fragment))


def detect_spa_routing(seen_urls: list[str]) -> bool:
    fragments = [urlparse(url).fragment for url in seen_urls if urlparse(url).fragment]
    route_like = [f for f in fragments if "/" in f or len(f) > 5]
    return len(set(route_like)) >= 3


def is_numeric(segment: str) -> bool:
    return segment.isdigit()


def is_uuid(segment: str) -> bool:
    return bool(UUID_RE.match(segment))


def is_date_pattern(segment: str) -> bool:
    try:
        date.fromisoformat(segment)
        return True
    except ValueError:
        return False


def has_mixed_chars(segment: str) -> bool:
    return any(ch.isdigit() for ch in segment) and any(ch.isalpha() for ch in segment)


def detect_url_template(url: str) -> str | None:
    parsed = urlparse(url)
    raw = parsed.path or "/"
    segments = [s for s in raw.strip("/").split("/") if s]
    if not segments:
        return None

    out: list[str] = []
    changed = False
    for seg in segments:
        if is_numeric(seg) or is_uuid(seg):
            out.append("{id}")
            changed = True
        elif is_date_pattern(seg):
            out.append("{date}")
            changed = True
        elif len(seg) > 20 and has_mixed_chars(seg):
            out.append("{slug}")
            changed = True
        else:
            out.append(seg)

    if not changed:
        return None

    return "/" + "/".join(out)


def detect_page_type(url: str, title: str | None = None) -> str:
    parsed = urlparse(url)
    path = (parsed.path or "/").lower()
    query = (parsed.query or "").lower()
    _ = (title or "").lower()

    if path in {"/", "", "/index.html", "/home"}:
        return "homepage"

    # Amazon-focused route hints.
    if any(p in path for p in ["/ap/signin", "/ap/register"]):
        return "form"
    if any(p in path for p in ["/gp/your-account", "/your-account"]):
        return "profile"
    if any(p in path for p in ["/gp/css/order-history", "/order-history", "/your-orders"]):
        return "profile"

    if any(p in path for p in ["/gp/cart", "/cart", "/basket"]):
        return "cart"
    if any(
        p in path
        for p in [
            "/checkout",
            "/onepagecheckout",
            "/gp/buy",
            "/buy/",
            "/payment",
            "/billing",
            "/delivery",
            "/shipping",
            "/address",
            "/spc/handlers",
        ]
    ):
        return "checkout"

    if path.startswith("/s") or path == "/b" or path.startswith("/b/") or "/gp/browse" in path or "node=" in query:
        return "category"

    if any(p in path for p in ["/dp/", "/gp/product/", "/gp/aw/d/"]):
        return "product_detail"
    if any(p in path for p in ["/product/", "/item/", "/p/"]):
        return "product"
    if "/catalogue/" in path and "/category/" not in path:
        return "product_detail"
    if any(p in path for p in ["/category/", "/shop/", "/collections/", "/c/"]):
        return "category"

    if any(p in path for p in ["/blog/", "/article/", "/post/", "/news/"]):
        return "article"
    if any(p in path for p in ["/author/", "/profile/", "/user/", "/member/"]):
        return "profile"

    if any(p in path for p in ["/faq", "/help", "/support", "/docs/", "/documentation"]):
        return "support"
    if "/contact" in path:
        return "contact"

    if any(p in path for p in ["/login", "/signin", "/signup", "/register"]):
        return "form"

    if "/search" in path:
        return "search"

    if "/pricing" in path or "/plans" in path:
        return "pricing"

    return "other"
