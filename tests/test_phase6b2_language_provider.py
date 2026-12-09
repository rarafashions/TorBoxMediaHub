import unittest
from unittest.mock import patch
import subtitle_engine

class FakeResponse:
    def __init__(self, status=200, payload=None, content=b'1\n00:00:01,000 --> 00:00:02,000\nA valid subtitle line\n'):
        self.status_code = status
        self._payload = payload
        self.content = content
    def json(self):
        return self._payload

class Phase6B2Tests(unittest.TestCase):
    @patch('subtitle_engine._download_provided_subtitle', return_value='/tmp/sub_id.srt')
    @patch('subtitle_engine._downloaded_subtitle_passes_audit', return_value=True)
    @patch('subtitle_engine.HTTP_SESSION.post')
    @patch('subtitle_engine.HTTP_SESSION.get')
    def test_opensubtitles_api_is_limited_to_requested_indonesian(self, get, post, audit, download):
        get.return_value = FakeResponse(payload={
            'data': [{
                'attributes': {
                    'language': 'id',
                    'release': 'Example.Film.2026',
                    'files': [{'file_id': 10, 'file_name': 'Example.Film.id.srt'}],
                    'feature_details': {'title': 'Example Film', 'year': 2026},
                }
            }]
        })
        post.return_value = FakeResponse(payload={'link': 'https://download.example/sub.srt'})
        result = subtitle_engine._search_opensubtitles_api(
            'Example Film', 'unique', target_language='id', opensubtitles_api_key='key'
        )
        self.assertEqual(result, ('/tmp/sub_id.srt', 'id'))
        search_call = get.call_args
        self.assertTrue(search_call.args[0].endswith('/subtitles'))
        self.assertIn(('languages', 'id'), search_call.kwargs['params'])
        self.assertNotIn(('languages', 'en'), search_call.kwargs['params'])
        self.assertEqual(search_call.kwargs['headers']['Api-Key'], 'key')
        download_call = post.call_args
        self.assertTrue(download_call.args[0].endswith('/download'))
        self.assertEqual(download_call.kwargs['json']['file_id'], 10)
        self.assertEqual(download.call_args.args[1], 'unique_id')

    @patch('subtitle_engine._search_external_subtitle', return_value=('/tmp/en.srt', 'en', 'opensubtitles'))
    def test_language_fetch_rejects_result_for_wrong_language(self, search):
        result = subtitle_engine.fetch_subtitle_for_language({'id': 99, 'title':'Example', 'source_type':'cloud'}, 'id')
        self.assertIsNone(result)

    def test_invalid_language_rejected(self):
        with self.assertRaises(ValueError):
            subtitle_engine.fetch_subtitle_for_language({'id':1}, 'ms')

if __name__ == '__main__':
    unittest.main()
