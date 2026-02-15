import unittest

from crawler.sitemap import parse_sitemap_xml


class SitemapTests(unittest.TestCase):
    def test_urlset(self) -> None:
        xml = """
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url>
            <loc>https://example.com/</loc>
            <priority>1.0</priority>
            <changefreq>daily</changefreq>
          </url>
          <url>
            <loc>https://example.com/blog</loc>
          </url>
        </urlset>
        """
        entries, children = parse_sitemap_xml(xml)
        self.assertEqual(len(entries), 2)
        self.assertEqual(children, [])
        self.assertEqual(entries[0].loc, "https://example.com/")
        self.assertEqual(entries[0].priority, 1.0)
        self.assertEqual(entries[1].priority, 0.5)

    def test_sitemap_index(self) -> None:
        xml = """
        <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <sitemap>
            <loc>https://example.com/sitemap-pages.xml</loc>
          </sitemap>
          <sitemap>
            <loc>https://example.com/sitemap-products.xml</loc>
          </sitemap>
        </sitemapindex>
        """
        entries, children = parse_sitemap_xml(xml)
        self.assertEqual(entries, [])
        self.assertEqual(len(children), 2)


if __name__ == "__main__":
    unittest.main()
