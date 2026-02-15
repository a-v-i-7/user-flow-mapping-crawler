from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urljoin
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET


@dataclass(slots=True)
class SitemapEntry:
    loc: str
    priority: float
    changefreq: str | None
    lastmod: str | None


def _safe_float(value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _text(elem: ET.Element, tag: str) -> str | None:
    node = elem.find(tag)
    if node is not None and node.text:
        return node.text.strip()
    return None


def _tag_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def parse_sitemap_xml(xml_content: str) -> tuple[list[SitemapEntry], list[str]]:
    root = ET.fromstring(xml_content)
    kind = _tag_name(root.tag)

    entries: list[SitemapEntry] = []
    child_sitemaps: list[str] = []

    if kind == "urlset":
        for url_elem in root:
            if _tag_name(url_elem.tag) != "url":
                continue
            loc = _text(url_elem, "{*}loc")
            if not loc:
                continue
            entries.append(
                SitemapEntry(
                    loc=loc,
                    priority=_safe_float(_text(url_elem, "{*}priority"), 0.5),
                    changefreq=_text(url_elem, "{*}changefreq"),
                    lastmod=_text(url_elem, "{*}lastmod"),
                )
            )

    if kind == "sitemapindex":
        for sm_elem in root:
            if _tag_name(sm_elem.tag) != "sitemap":
                continue
            loc = _text(sm_elem, "{*}loc")
            if loc:
                child_sitemaps.append(loc)

    return entries, child_sitemaps


def _fetch_text(url: str, user_agent: str, timeout_s: int) -> str:
    req = Request(url, headers={"User-Agent": user_agent})
    with urlopen(req, timeout=timeout_s) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def parse_sitemaps(
    site_url: str,
    user_agent: str,
    robots_sitemaps: Iterable[str] | None = None,
    timeout_s: int = 10,
    max_sitemaps: int = 100,
) -> list[SitemapEntry]:
    candidates = [
        urljoin(site_url.rstrip("/") + "/", "sitemap.xml"),
        urljoin(site_url.rstrip("/") + "/", "sitemap_index.xml"),
    ]
    if robots_sitemaps:
        candidates.extend(list(robots_sitemaps))

    queue: list[str] = list(dict.fromkeys(candidates))
    seen: set[str] = set()
    out: list[SitemapEntry] = []

    while queue and len(seen) < max_sitemaps:
        sm_url = queue.pop(0)
        if sm_url in seen:
            continue
        seen.add(sm_url)

        try:
            xml_content = _fetch_text(sm_url, user_agent=user_agent, timeout_s=timeout_s)
            entries, children = parse_sitemap_xml(xml_content)
            out.extend(entries)
            for child in children:
                if child not in seen:
                    queue.append(child)
        except Exception:
            continue

    dedup: dict[str, SitemapEntry] = {}
    for entry in out:
        if entry.loc not in dedup:
            dedup[entry.loc] = entry
        elif entry.priority > dedup[entry.loc].priority:
            dedup[entry.loc] = entry
    return list(dedup.values())
