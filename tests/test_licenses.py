from html.parser import HTMLParser
from pathlib import Path
import unittest

from app import app


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.hrefs.extend(value for key, value in attrs if key == 'href')


class PublicLicenseTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_notice_page_links_serve_complete_retained_text(self):
        response = self.client.get('/third-party-licenses')
        self.assertEqual(response.status_code, 200)
        links = Links()
        links.feed(response.get_data(as_text=True))
        for href in links.hrefs:
            if href.startswith('/'):
                with self.subTest(href=href):
                    linked = self.client.get(href.split('#')[0])
                    self.assertEqual(linked.status_code, 200)
                    linked.close()
        expected = {
            '/third-party-licenses/inventory.txt': 'THIRD_PARTY_LICENSES.md',
            '/static/fonts/OFL.txt': 'static/fonts/OFL.txt',
            **{f'/third-party-licenses/{name}': f'licenses/{name}' for name in
               ('Edlib-MIT.txt', 'Biopython.txt', 'Parasail.txt', 'Cloudflare-MIT.txt')},
        }
        for href, filename in expected.items():
            with self.subTest(href=href):
                self.assertIn(href, links.hrefs)
                served = self.client.get(href)
                self.assertEqual(served.get_data(), (Path(app.root_path) / filename).read_bytes())
                served.close()

    def test_notice_downloads_do_not_expose_other_files(self):
        for path in ('app.py', 'README.md', '..%2Fapp.py', '%2e%2e%5capp.py'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get('/third-party-licenses/' + path).status_code, 404)


if __name__ == '__main__':
    unittest.main()
