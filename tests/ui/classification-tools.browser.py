"""Standalone prepared classification tools: all backend calls are mocked."""
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
os.chdir(ROOT)
class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

server = ThreadingHTTPServer(('127.0.0.1', 0), Quiet)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    with sync_playwright() as p:
        options = {'headless': True, 'args': ['--no-sandbox']}
        if os.environ.get('TMH_QA_CHROMIUM'):
            options['executable_path'] = os.environ['TMH_QA_CHROMIUM']
        browser = p.chromium.launch(**options)
        for width, height in ((1440, 900), (1280, 800)):
            page = browser.new_page(viewport={'width': width, 'height': height})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(f'http://127.0.0.1:{server.server_port}/') else route.abort())
            page.goto(f'http://127.0.0.1:{server.server_port}/', wait_until='domcontentloaded')
            page.evaluate('''async () => {
              const {el} = await import('/static/ui/core/dom.js');
              const {createClassificationTools} = await import('/static/ui/views/classification-tools.js');
              document.body.replaceChildren();
              window.calls = []; window.updates = []; window.confirmations = []; window.decisions = [];
              window.ids = Array.from({length: 501}, (_, i) => i + 1);
              window.failSecond = false; window.conflictSecond = false; window.partialFirst = false;
              const api = async (path, options = {}) => {
                const body = options.body ? JSON.parse(options.body) : null;
                window.calls.push({path, method: options.method || 'GET', body});
                if (path === '/api/classification/learned-rules') return {ok:true, rules:[{id:9, rule_type:'studio', pattern:'<img src=x onerror=alert(1)>', category:'jav', hit_count:3}]};
                if (path === '/api/classification/learned-rules/sync') return {ok:true, scanned:3, rules_added:2, rules_updated:0, rules_unchanged:1};
                if (path.endsWith('/preview')) return {ok:true, scanned:2, rules_available:1, matches:[{id:1, title:'Example', current_category:'uncategorized', proposed_category:'jav', matched_rule:'studio'}]};
                if (path === '/api/classification/learned-rules/9') return {ok:true};
                if (path === '/api/media/bulk-classification') {
                  if (window.failSecond && body.media_ids[0] === 501) throw new Error('offline');
                  if (window.conflictSecond && body.media_ids[0] === 501) { const error = new Error('Busy'); error.status = 409; error.conflict = true; throw error; }
                  if (window.partialFirst) return {ok:true, partial:true, updated:499, skipped:0, skipped_locked:0, skipped_not_found:0, skipped_already_classified:0, failed_count:1, learning_failed_count:2, learned_rules_added:3, updated_ids:body.media_ids.slice(0,499)};
                  return {ok:true, partial:false, failed_count:0, learning_failed_count:0, updated:body.media_ids.length, skipped:0, skipped_locked:0, skipped_not_found:0, skipped_already_classified:0, learned_rules_added:1, updated_ids:body.media_ids};
                }
                throw new Error('unexpected request');
              };
              const tools = createClassificationTools({el, api, jsonBody: (obj) => ({method:'POST', body: JSON.stringify(obj)}), confirmDialog: async (opts) => {window.confirmations.push(opts); return window.decisions.shift() ?? false;}, selectedIds: () => window.ids, onUpdated: async (summary) => {window.updates.push(summary);}});
              document.body.append(tools.node);
            }''')
            assert page.evaluate('window.calls.length') == 0
            page.get_by_role('button', name='Classify selected').click()
            page.get_by_text('Choose a classification category.').wait_for()
            page.get_by_label('Classification category').select_option('jav')
            page.evaluate('window.decisions.push(false)')
            page.get_by_role('button', name='Classify selected').click()
            assert page.evaluate('window.calls.length') == 0
            page.get_by_role('button', name='Load learned rules').click()
            page.get_by_text('1 learned rule(s) loaded (maximum 500).').wait_for()
            assert page.locator('.v6-classification-rules img').count() == 0
            page.get_by_role('button', name='Preview suggested classifications').click()
            page.get_by_text('Scanned 2 (maximum 200); 1 suggestion(s). No classifications were changed.').wait_for()
            assert page.evaluate("window.calls.filter(c => c.path === '/api/media/bulk-classification').length") == 0
            page.evaluate('window.decisions.push(true)')
            page.get_by_role('button', name='Learn from manual classifications').click()
            page.get_by_text('Scanned 3 manually classified item(s); added 2, updated 0, unchanged 1 rule(s).').wait_for()
            page.evaluate('window.decisions.push(false)')
            page.get_by_role('button', name='Delete rule', exact=False).click()
            assert page.evaluate("window.calls.filter(c => c.method === 'DELETE').length") == 0
            page.evaluate('window.decisions.push(true)')
            page.get_by_role('button', name='Delete rule', exact=False).click()
            page.get_by_text('Rule deleted. Existing classifications were not changed.').wait_for()
            page.evaluate('window.decisions.push(true); window.failSecond = true')
            page.get_by_role('button', name='Classify selected').click()
            page.get_by_text('Some items or rule updates failed.', exact=False).wait_for()
            calls = page.evaluate("window.calls.filter(c => c.path === '/api/media/bulk-classification')")
            assert [len(c['body']['media_ids']) for c in calls] == [500, 1]
            assert all(c['body']['include_locked'] is False and c['body']['lock'] and c['body']['learn'] for c in calls)
            assert page.evaluate('window.updates[0].updated_ids.length') == 500
            assert '1 item(s) not confirmed' in page.locator('[role=status]').inner_text()
            page.evaluate('window.ids=[1]; window.failSecond=false; window.partialFirst=true; window.decisions.push(true)')
            page.get_by_role('button', name='Classify selected').click()
            page.get_by_text('failed 1; learned-rule saves failed 2', exact=False).wait_for()
            page.evaluate('window.ids=Array.from({length:501},(_,i)=>i+1); window.partialFirst=false; window.conflictSecond=true; window.decisions.push(true)')
            page.get_by_role('button', name='Classify selected').click()
            page.get_by_text('Blocked by an active Library task (HTTP 409)', exact=False).wait_for()
            assert '1 item(s) not confirmed' in page.locator('[role=status]').inner_text()
            assert not errors, errors
            page.close()
        browser.close()
        print('PASS: standalone contract, explicit confirmation, preview, rule delete, safe text, partial batches, 1440/1280')
finally:
    server.shutdown()
    thread.join()


