"""Isolated Library UI + real bulk-classification backend regression."""
import os, sys, tempfile, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs): pass

with tempfile.TemporaryDirectory(prefix='classification_ui_') as data:
    os.environ['TBH_DATA_DIR'] = data
    os.environ['TBH_NEWS_SCHEDULER'] = '0'
    import app as app_module
    import database_manager as db
    with db.get_connection() as conn:
        for key, title, locked in [('one','ZXXY-101',0),('two','ZXXY-102',1)]:
            conn.execute('''INSERT INTO media_items (unique_key,source_type,file_name,parent_name,title,normalized_title,content_category,classification_status,classification_method,classification_locked,metadata_source,created_at,updated_at) VALUES (?, 'local', ?, 'Fixture', ?, ?, 'uncategorized', 'pending', 'no_engine_matched', ?, 'none', '2026-01-01', '2026-01-01')''', (key,title+'.mp4',title,title,locked))
        conn.commit()
    server = make_server('127.0.0.1',0,app_module.app,threaded=True,request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    try:
        with sync_playwright() as p:
            opts={'headless':True,'args':['--no-sandbox']}
            if os.environ.get('TMH_QA_CHROMIUM'): opts['executable_path']=os.environ['TMH_QA_CHROMIUM']
            browser=p.chromium.launch(**opts)
            page=browser.new_page(viewport={'width':int(os.environ.get('TMH_QA_WIDTH','1440')),'height':800})
            errors=[]; page.on('pageerror',lambda e: errors.append(str(e)))
            page.route('**/*',lambda route: route.continue_() if route.request.url.startswith(f'http://127.0.0.1:{server.server_port}/') else route.abort())
            page.goto(f'http://127.0.0.1:{server.server_port}/library',wait_until='domcontentloaded')
            page.get_by_role('button',name='Needs attention',exact=True).click()
            assert page.get_by_label('Filter classification').input_value() == 'attention'
            page.get_by_role('button',name='Select items',exact=True).click()
            page.get_by_label('Select ZXXY-101').check()
            page.get_by_label('Select ZXXY-102').check()
            page.get_by_role('button',name='Classify selected',exact=True).click()
            dialog=page.get_by_role('dialog',name='Classification & learned rules')
            dialog.get_by_label('Classification category').select_option('jav')
            # Advisory task snapshot blocks the write while a Library task is active.
            page.route('**/api/tasks', lambda route: route.fulfill(json={'ok':True,'tasks':[{'task_type':'sync'}]}))
            dialog.get_by_role('button',name='Classify selected').click()
            page.get_by_role('dialog',name='Classify selected items?').get_by_role('button',name='Classify',exact=True).click()
            dialog.get_by_text('Another Library task or classification is running.',exact=False).wait_for()
            with db.get_connection() as conn:
                assert all(row['content_category']=='uncategorized' for row in conn.execute('SELECT content_category FROM media_items'))
            page.unroute('**/api/tasks')
            dialog.get_by_role('button',name='Classify selected').click()
            page.get_by_role('dialog',name='Classify selected items?').get_by_role('button',name='Classify',exact=True).click()
            dialog.get_by_text('Updated 1; skipped 1',exact=False).wait_for(timeout=15000)
            with db.get_connection() as conn:
                rows=conn.execute('SELECT content_category, classification_locked FROM media_items ORDER BY id').fetchall()
                assert rows[0]['content_category']=='jav' and rows[0]['classification_locked']==1
                assert rows[1]['content_category']=='uncategorized' and rows[1]['classification_locked']==1
            dialog.get_by_role('button',name='Load learned rules').click()
            dialog.get_by_role('button',name='Delete rule',exact=False).first.wait_for()
            dialog.get_by_role('button',name='Preview suggested classifications').click()
            dialog.get_by_text('No classifications were changed.',exact=False).wait_for()
            dialog.get_by_role('button',name='Delete rule',exact=False).first.click()
            page.get_by_role('dialog',name='Delete learned rule?').get_by_role('button',name='Delete rule').click()
            dialog.get_by_text('Rule deleted. Existing classifications were not changed.').wait_for()
            assert not errors, errors
            browser.close()
        print('PASS: real backend, isolated database, explicit bulk classification, locked skip, rules and preview')
    finally:
        server.shutdown();thread.join()
