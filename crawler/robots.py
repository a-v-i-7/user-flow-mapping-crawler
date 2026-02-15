from __future__ import annotations

from dataclasses import dataclass
from urllib import robotparser
from urllib.parse import urljoin
from urllib.request import Request, urlopen


@dataclass(slots=True)
class RobotsData:
    robots_url: str
    crawl_delay_s: float | None
    sitemap_urls: list[str]
    parser: robotparser.RobotFileParser

    def is_allowed(self, user_agent: str, url: str) -> bool:
        return self.parser.can_fetch(user_agent, url)


def parse_robots(site_url: str, user_agent: str, timeout_s: int = 8) -> RobotsData:
    robots_url = urljoin(site_url.rstrip("/") + "/", "robots.txt")
    parser = robotparser.RobotFileParser()
    parser.set_url(robots_url)

    content = ""
    try:
        req = Request(robots_url, headers={"User-Agent": user_agent})
        with urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            content = raw
            parser.parse(raw.splitlines())
    except Exception:
        parser.parse([])

    crawl_delay = parser.crawl_delay(user_agent)
    if crawl_delay is None:
        crawl_delay = parser.crawl_delay("*")

    sitemap_urls = extract_sitemaps_from_robots(content, site_url)
    return RobotsData(
        robots_url=robots_url,
        crawl_delay_s=float(crawl_delay) if crawl_delay is not None else None,
        sitemap_urls=sitemap_urls,
        parser=parser,
    )


def extract_sitemaps_from_robots(content: str, site_url: str) -> list[str]:
    out: list[str] = []
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key.strip().lower() != "sitemap":
            continue
        loc = value.strip()
        if not loc:
            continue
        if loc.startswith("/"):
            loc = urljoin(site_url.rstrip("/") + "/", loc.lstrip("/"))
        out.append(loc)
    return list(dict.fromkeys(out))
