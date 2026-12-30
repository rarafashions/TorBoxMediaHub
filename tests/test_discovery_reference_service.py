"""Offline checks for public reference adapters and fallback boundaries."""
import unittest
from unittest.mock import patch
import discovery_reference_service as ref
import import_policy
import search_providers
import app as tbh
import routes_discovery

class Response:
    def __init__(self, status, text):
        self.status_code, self.text = status, text

class ReferenceTests(unittest.TestCase):
    def test_get_never_calls_reference_providers_without_cache(self):
        routes_discovery._DISCOVER_CACHE.clear()
        routes_discovery._TOP10_CACHE.clear()
        client = tbh.app.test_client()
        with patch.object(ref, 'search_catalog') as catalog, patch.object(ref, 'netflix_top10') as netflix, patch.object(ref, 'prime_top10') as prime:
            self.assertEqual(client.get('/api/discover?category=general_movie').status_code, 404)
            self.assertEqual(client.get('/api/discover/top10?region=US').status_code, 404)
            self.assertEqual(client.get('/api/movies/search?q=example').status_code, 405)
            self.assertEqual(client.get('/api/curated/feeds/best_of_letterboxd').status_code, 405)
            self.assertEqual(client.get('/api/curated/feeds/best_of_letterboxd/123/sources').status_code, 405)
            self.assertEqual(client.get('/api/adult/feeds/rt_sexiest_all_time').status_code, 405)
            self.assertEqual(client.get('/api/adult/feeds/SEXIEST_ALL_TIME').status_code, 405)
            self.assertEqual(client.get('/api/adult/feeds/sexiest_all_time/123/sources').status_code, 405)
        catalog.assert_not_called()
        netflix.assert_not_called()
        prime.assert_not_called()

    def test_discovery_get_reads_a_warm_cache(self):
        routes_discovery._DISCOVER_CACHE.clear()
        item = {'id': 'rt:example', 'title': 'Example', 'category': 'general_movie'}
        with patch.object(ref, 'search_catalog', return_value={'ok': True, 'status': 'ok', 'items': [item]}) as catalog:
            client = tbh.app.test_client()
            url = '/api/discover?category=general_movie&query=example'
            self.assertEqual(client.post(url).status_code, 200)
            body = client.get(url).get_json()
        self.assertTrue(body['cached'])
        self.assertEqual(body['results'][0]['title'], 'Example')
        catalog.assert_called_once()

    def test_reference_provenance_survives_import_sanitization(self):
        hint = import_policy._sanitize_import_metadata({'name': 'Example', '_metadataSource': 'reference'})
        self.assertEqual(hint['_metadataSource'], 'reference')
        self.assertIn('Reference', import_policy._import_origin_label(hint))

    def test_query_filters_category_and_never_uses_tmdb(self):
        rows = [{'title': 'Example', 'rt_url': 'https://www.rottentomatoes.com/m/example'}, {'title': 'Example', 'rt_url': 'https://www.rottentomatoes.com/tv/example'}, {'title': 'Example', 'rt_url': 'https://evil.example/m/example'}]
        with patch.object(ref.movie_feeds, '_search_rt', return_value=(rows, 'ok')), patch.object(ref.movie_feeds, '_search_tmdb', side_effect=AssertionError('TMDb called')):
            result = ref.search_catalog('general_movie', 'example')
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['items'][0]['category'], 'general_movie')

    def test_access_denial_does_not_trigger_browser_fallback(self):
        with patch.object(ref.movie_feeds, '_search_rt', return_value=([], 'http_403')), patch.object(ref.scraper, 'scrape_with_playwright') as browser:
            result = ref.search_catalog('general_movie', 'example')
        self.assertEqual(result['status'], 'blocked')
        browser.assert_not_called()

    def test_source_search_does_not_resolve_tmdb_ids_via_api(self):
        with patch.object(search_providers.db, 'get_settings', return_value={'tmdb_api_key': 'test'}), \
             patch.object(search_providers, '_resolve_imdb_id_from_tmdb') as lookup, \
             patch.object(search_providers, '_search_public_torrent_candidates', return_value=[]) as series, \
             patch.object(search_providers.disc_idx, 'run_provider_jobs', return_value=([], [])):
            for category in ('general_movie', 'tv_show'):
                search_providers._search_universal_torrent_candidates('Example', category=category, tmdb_id=123, resolve_tmdb_api=False)
        lookup.assert_not_called()
        self.assertFalse(series.call_args.kwargs['resolve_tmdb_api'])

    def test_http_empty_uses_browser(self):
        item = {'title': 'Example', 'source_url': 'https://www.rottentomatoes.com/m/example'}
        with patch.object(ref.movie_feeds, '_search_rt', return_value=([], 'no_results')), patch.object(ref.scraper, 'scrape_http_url', return_value={'ok': True, 'items': [], 'status': 'ok'}), patch.object(ref.scraper, 'PLAYWRIGHT_AVAILABLE', True), patch.object(ref.scraper, 'scrape_with_playwright', return_value={'ok': True, 'items': [item], 'status': 'ok', 'tier': 'tier2_playwright'}) as browser:
            result = ref.search_catalog('general_movie', 'example')
        self.assertEqual(result['items'][0]['title'], 'Example')
        browser.assert_called_once()

    def test_netflix_country_validation(self):
        html = '<title>Netflix Top 10 in Indonesia</title><table><tr><td data-uia="top10-table-row-title"><button>Example Film</button></td></tr></table>'
        with patch.object(ref.movie_feeds.meta_eng.HTTP_SESSION, 'get', return_value=Response(200, html)):
            self.assertEqual(ref.netflix_top10('ID')['items'][0]['title'], 'Example Film')
            self.assertEqual(ref.netflix_top10('US')['status'], 'region_unverified')
        self.assertEqual(ref.netflix_top10('FR')['status'], 'region_unsupported')

    def test_prime_rejects_unverified_country(self):
        with patch.object(ref.movie_feeds.meta_eng.HTTP_SESSION, 'get', return_value=Response(200, '<h2>Top 10</h2>')):
            self.assertEqual(ref.prime_top10('US')['status'], 'region_unverified')
        self.assertEqual(ref.prime_top10('ID')['status'], 'region_unsupported')

    def test_prime_verified_rail_only(self):
        html = '<section><h2>Top 10 in the US</h2><a href="/detail/abc" aria-label="Example"></a></section>'
        with patch.object(ref.movie_feeds.meta_eng.HTTP_SESSION, 'get', return_value=Response(200, html)):
            result = ref.prime_top10('US')
        self.assertEqual([row['title'] for row in result['items']], ['Example'])
        self.assertEqual(result['items'][0]['media_type'], 'unknown')
