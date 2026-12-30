"""Reference Top 10 rails: provider errors and cache behavior."""
import unittest
from unittest.mock import patch
import app as tbh
import routes_discovery as routes

class Top10RouteTests(unittest.TestCase):
    def setUp(self):
        routes._TOP10_CACHE.clear()

    def test_invalid_region(self):
        self.assertEqual(tbh.app.test_client().post('/api/discover/top10?region=usa').status_code, 400)

    def test_reference_rails_without_tmdb_key_and_cached(self):
        def catalog(category, **kwargs):
            return {'ok': True, 'status': 'ok', 'items': [{'id': f'{category}:{i}', 'title': f'Item {i}', 'category': category} for i in range(10)]}
        chart = {'ok': True, 'status': 'ok', 'items': [{'id': 'netflix:1', 'title': 'Film'}]}
        unavailable = {'ok': False, 'status': 'region_unverified', 'items': []}
        with patch.object(routes.reference_discovery, 'search_catalog', side_effect=catalog) as search, patch.object(routes.reference_discovery, 'netflix_top10', return_value=chart), patch.object(routes.reference_discovery, 'prime_top10', return_value=unavailable), patch.object(routes.meta_eng.HTTP_SESSION, 'get', side_effect=AssertionError('unexpected TMDb request')):
            client = tbh.app.test_client()
            first = client.post('/api/discover/top10?region=US').get_json()
            second = client.post('/api/discover/top10?region=US').get_json()
        sections = {s['key']: s for s in first['sections']}
        self.assertEqual(len(sections['general_movies']['items']), 10)
        self.assertEqual(len(sections['tv_shows']['items']), 10)
        self.assertEqual(len(sections['netflix']['items']), 1)
        self.assertEqual(sections['prime_video']['status'], 'region_unverified')
        self.assertEqual(sections['prime_video']['items'], [])
        self.assertTrue(second['cached'])
        self.assertEqual(search.call_count, 2)

    def test_unavailable_sources_do_not_cache(self):
        unavailable = {'ok': False, 'status': 'blocked', 'items': []}
        with patch.object(routes.reference_discovery, 'search_catalog', return_value=unavailable), patch.object(routes.reference_discovery, 'netflix_top10', return_value=unavailable), patch.object(routes.reference_discovery, 'prime_top10', return_value=unavailable):
            body = tbh.app.test_client().post('/api/discover/top10').get_json()
        self.assertEqual(len(body['errors']), 4)
        self.assertEqual(routes._TOP10_CACHE, {})
