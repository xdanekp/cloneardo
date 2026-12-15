import unittest

from app import app


class LocalIssueReportingTests(unittest.TestCase):
    def test_analysis_container_does_not_accept_reports(self):
        with app.test_client() as client:
            config = client.get('/api/issue-reports/config')
            self.assertEqual(config.get_json(), {'enabled': False})
            self.assertEqual(config.headers['Cache-Control'], 'no-store')
            result = client.post('/api/issue-reports', json={'description': 'Do not forward this text'})
            self.assertEqual(result.status_code, 503)
            self.assertIsInstance(result.get_json()['error'], str)
            self.assertEqual(client.get('/api/issue-reports').status_code, 405)

    def test_shared_footer_dialog_and_module_are_served_on_all_html_pages(self):
        with app.test_client() as client:
            for path in ('/', '/how-it-works', '/third-party-licenses'):
                with self.subTest(path=path):
                    result = client.get(path)
                    self.assertEqual(result.status_code, 200)
                    page = result.get_data(as_text=True)
                    self.assertIn('id="reportIssueOpen"', page)
                    self.assertIn('<dialog id="reportIssueDialog"', page)
                    self.assertIn('report-issue.mjs', page)
                    self.assertNotIn('challenges.cloudflare.com/turnstile/v0/api.js', page)
            module = client.get('/static/report-issue.mjs')
            self.assertEqual(module.status_code, 200)
            self.assertIn(module.mimetype, ('text/javascript', 'application/javascript'))
            module.close()


if __name__ == '__main__':
    unittest.main()
