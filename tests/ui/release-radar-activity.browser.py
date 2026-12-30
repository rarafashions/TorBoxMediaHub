"""Isolated browser regression for Release Radar activity reporting."""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
with tempfile.TemporaryDirectory(prefix='radar_activity_') as data:
    os.environ['TBH_DATA_DIR'] = os.path.abspath(data)
    os.environ['TBH_NEWS_SCHEDULER'] = '0'
    import app as app_module
    server = make_server('127.0.0.1', 0, app_module.app, threaded=True, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as p:
            launch = {'headless': True, 'args': ['--no-sandbox']}
            if os.environ.get('TMH_QA_CHROMIUM'):
                launch['executable_path'] = os.environ['TMH_QA_CHROMIUM']
            browser = p.chromium.launch(**launch)
            for width, height in ((1440, 900), (1280, 800)):
                page = browser.new_page(viewport={'width': width, 'height': height})
                page.add_init_script("sessionStorage.setItem('tmh_radar_auto_general','1')")
                errors, outcomes = [], []
                page.on('pageerror', lambda error: errors.append(str(error)))
                watch = {'watch_key': 'a', 'label': 'Example topic', 'prompt': 'example', 'category': 'general', 'last_count': 1, 'new_count': 1, 'last_checked_at': '2099-01-01T00:00:00', 'new_titles': [{'title': 'Saved title'}], 'plan': {}}
                outcomes.extend([
                    {'outcome': 'partial', 'checked': 1, 'failed': 1, 'partial': 1, 'deferred': 2, 'total_new': 1, 'errors': [{'label': 'Broken topic'}], 'partial_watches': [{'label': 'Partial topic'}]},
                    {'outcome': 'failed', 'checked': 0, 'failed': 1, 'partial': 0, 'deferred': 0, 'total_new': 0, 'errors': [{'label': 'Broken topic', 'error': 'private-token'}]},
                    {'outcome': 'not_checked', 'checked': 0, 'failed': 0, 'partial': 0, 'deferred': 0, 'total_new': 0},
                    {'outcome': 'completed', 'checked': 1, 'failed': 0, 'partial': 0, 'deferred': 0, 'total_new': 0},
                ])
                def handle(route):
                    parsed = urlparse(route.request.url)
                    path = parsed.path
                    result = None
                    if path == '/api/news/agent/watches':
                        result = {'ok': True, 'watches': [watch]}
                    elif path == '/api/news/agent/watches/check':
                        assert route.request.method == 'POST'
                        result = {'ok': True, 'task': {'status': 'completed', 'result': {'ok': True, **outcomes.pop(0)}}}
                    elif path.startswith('/api/news/'):
                        result = {'ok': True, 'items': [], 'watches': [], 'sources': [], 'articles': [], 'picks': [], 'needs_refresh': False}
                    if result is not None:
                        route.fulfill(status=200, content_type='application/json', body=json.dumps(result))
                    elif parsed.hostname not in ('127.0.0.1', 'localhost'):
                        route.abort()
                    else:
                        route.continue_()
                page.route('**/*', handle)
                page.goto(f'http://127.0.0.1:{server.server_port}/news/general', wait_until='domcontentloaded')
                page.get_by_text('Example topic', exact=True).wait_for()
                for expected in ('Release Radar check incomplete.', 'Release Radar could not check', 'No topics were checked.', 'Release Radar check completed.'):
                    page.get_by_role('button', name='Check updates').click()
                    page.locator('.tmh-radar-activity').get_by_text(expected, exact=False).wait_for(timeout=10000)
                    assert page.get_by_text('Saved title', exact=True).count() == 1
                    if 'incomplete' in expected:
                        for fragment in ('Broken topic', 'Partial topic', '2 topic(s) were not checked'):
                            assert fragment in page.locator('.tmh-radar-activity').inner_text()
                    if 'could not' in expected:
                        assert 'private-token' not in page.locator('.tmh-radar-activity').inner_text()
                assert page.locator('.tmh-radar-activity').get_attribute('role') == 'status'
                assert not errors, errors
                assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth')
                page.close()
            # Automatic failure must be visible without interaction and not expose error text.
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            calls = []
            def auto_handle(route):
                parsed = urlparse(route.request.url)
                path = parsed.path
                if path == '/api/news/agent/watches':
                    watch = {'watch_key': 'old', 'label': 'Old topic', 'prompt': 'old', 'category': 'general', 'last_count': 0, 'new_count': 0, 'last_checked_at': '', 'new_titles': [], 'plan': {}}
                    route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok': True, 'watches': [watch]}))
                elif path == '/api/news/agent/watches/check':
                    calls.append(route.request.post_data_json)
                    route.fulfill(status=503, content_type='application/json', body=json.dumps({'ok': False, 'error': 'private-token'}))
                elif path.startswith('/api/news/'):
                    route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok': True, 'items': [], 'watches': [], 'sources': [], 'articles': [], 'picks': [], 'needs_refresh': False}))
                elif parsed.hostname not in ('127.0.0.1', 'localhost'):
                    route.abort()
                else:
                    route.continue_()
            page.route('**/*', auto_handle)
            page.goto(f'http://127.0.0.1:{server.server_port}/news/general', wait_until='domcontentloaded')
            page.locator('.tmh-radar-activity').get_by_text('Release Radar check failed.', exact=False).wait_for(timeout=10000)
            assert len(calls) == 1 and calls[0].get('only_stale') is True
            assert 'private-token' not in page.locator('.tmh-radar-activity').inner_text()
            assert page.get_by_role('button', name='Check updates').is_enabled()
            page.close()
            page = browser.new_page(viewport={'width': 1280, 'height': 800})
            calls = []
            def auto_partial(route):
                parsed = urlparse(route.request.url)
                path = parsed.path
                if path == '/api/news/agent/watches':
                    watch = {'watch_key': 'old', 'label': 'Old topic', 'prompt': 'old', 'category': 'general', 'last_count': 1, 'new_count': 1, 'last_checked_at': '', 'new_titles': [{'title': 'Saved title'}], 'plan': {}}
                    route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok': True, 'watches': [watch]}))
                elif path == '/api/news/agent/watches/check':
                    calls.append(route.request.post_data_json)
                    result = {'ok': True, 'outcome': 'partial', 'checked': 1, 'failed': 1, 'partial': 0, 'deferred': 0, 'total_new': 0, 'errors': [{'label': 'Broken topic'}]}
                    route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok': True, 'task': {'status': 'completed', 'result': result}}))
                elif path.startswith('/api/news/'):
                    route.fulfill(status=200, content_type='application/json', body=json.dumps({'ok': True, 'items': [], 'watches': [], 'sources': [], 'articles': [], 'picks': [], 'needs_refresh': False}))
                elif parsed.hostname not in ('127.0.0.1', 'localhost'):
                    route.abort()
                else:
                    route.continue_()
            page.route('**/*', auto_partial)
            page.goto(f'http://127.0.0.1:{server.server_port}/news/general', wait_until='domcontentloaded')
            page.locator('.tmh-radar-activity').get_by_text('Release Radar check incomplete.', exact=False).wait_for(timeout=10000)
            assert 'Broken topic' in page.locator('.tmh-radar-activity').inner_text()
            assert page.get_by_text('Saved title', exact=True).count() == 1
            assert len(calls) == 1
            page.close()
            browser.close()
            print('PASS: partial, failed, no-check, success and automatic partial/failure; saved alerts; 1440/1280; no external providers')
    finally:
        server.shutdown()
        thread.join()
