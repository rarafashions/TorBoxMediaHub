import os,sqlite3,tempfile,unittest,zipfile,threading
from pathlib import Path
from unittest.mock import patch
import database_manager as db
import library_maintenance as lm

class MaintenanceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.old={k:getattr(db,k) for k in ('DB_DIR','DB_PATH','BACKUP_DIR','CACHE_DIR','PLAYLIST_DIR')}
  root=self.tmp.name;db.DB_DIR=os.path.join(root,'database');db.DB_PATH=os.path.join(db.DB_DIR,'test.db');db.BACKUP_DIR=os.path.join(root,'backups');db.CACHE_DIR=os.path.join(root,'cache');db.PLAYLIST_DIR=os.path.join(root,'playlists');db.init_db()
  os.makedirs(os.path.join(db.CACHE_DIR,'posters'),exist_ok=True);self.image=os.path.join(db.CACHE_DIR,'posters','cover.png');Path(self.image).write_bytes(b'fixture-cover')
  with db.get_connection() as c:
   for n,src,manual,locked,poster in [('automatic','tmdb',0,0,'tmdb'),('built-in','built_in',0,0,'built_in'),('manual','tmdb',1,1,'manual'),('manual-cover','tmdb',1,0,'manual'),('source-cover','tmdb',0,0,'built_in')]:
    c.execute("insert into media_items(unique_key,file_name,title,source_type,content_category,metadata_source,has_metadata,poster_source,poster_is_manual,title_is_manual,classification_locked,local_poster_path,tmdb_id,created_at,updated_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(n,n+'.mkv',n+' old','local','general_movie',src,1,poster,manual,locked,locked,self.image,123,'2026','2026'))
   c.execute("insert into settings(key,value) values('fixture_secret','private')")
   self.ids=[r[0] for r in c.execute('select id from media_items order by id')]
   c.execute("insert into media_subtitles(media_id,language,subtitle_path,subtitle_source,created_at,updated_at) values(?,?,?,?,?,?)",(self.ids[0],'en','embedded://fixture','embedded','2026','2026'));c.commit()
 def tearDown(self):
  for k,v in self.old.items():setattr(db,k,v)
  self.tmp.cleanup()
 def test_backup_reset_restore_keeps_sources_and_cache(self):
  preview=lm.reset_preview();self.assertEqual((preview['total'],preview['eligible'],preview['preserved']),(5,3,2))
  result=lm.reset_metadata();self.assertEqual(result['reset_items'],3);self.assertTrue(result['backup']['verified']);self.assertTrue(os.path.exists(self.image));self.assertEqual(lm.reset_preview()['eligible'],0)
  with db.get_connection() as c:
   rows=c.execute('select title,metadata_source,local_poster_path from media_items order by id').fetchall();self.assertEqual(rows[0][0],'automatic.mkv');self.assertIsNone(rows[0][2]);self.assertEqual(rows[1][0],'built-in old');self.assertEqual(rows[2][0],'manual old');self.assertEqual(rows[3][2],self.image);self.assertEqual(rows[4][2],self.image);self.assertEqual(c.execute('select count(*) from media_subtitles').fetchone()[0],1)
  os.remove(self.image)
  restored=lm.restore_backup(result['backup']['file_name']);self.assertTrue(restored['restored']);self.assertEqual(Path(self.image).read_bytes(),b'fixture-cover')
  with db.get_connection() as c:self.assertEqual(c.execute('select title from media_items where id=?',(self.ids[0],)).fetchone()[0],'automatic old');self.assertEqual(c.execute('select value from settings where key=?',('fixture_secret',)).fetchone()[0],'private')
 def test_provider_unavailable_is_not_saved_as_metadata_missing(self):
  db.upsert_media_item({"unique_key":"automatic","file_name":"automatic.mkv","_force_meta":True,"has_metadata":0,"metadata_source":"filename_parser","_lookup":{"status":"provider_unavailable"}})
  with db.get_connection() as c:
   row=c.execute("select status,message from media_process_events where media_id=? and stage='metadata' order by id desc limit 1",(self.ids[0],)).fetchone()
  self.assertEqual(row[0],"failed");self.assertIn("unavailable",row[1])
 def test_source_supplied_metadata_gap_is_not_recorded_as_provider_no_match(self):
  db.upsert_media_item({"unique_key":"automatic","file_name":"automatic.mkv","_force_meta":True,"content_category":"indo","metadata_source":"indo_keyword_classifier","has_metadata":0,"_lookup":{"provider":"local_indo_keyword_engine","status":"classified"}})
  with db.get_connection() as c:
   row=c.execute("select status,message from media_process_events where media_id=? and stage='metadata' order by id desc limit 1",(self.ids[0],)).fetchone()
  self.assertEqual(row[0],"missing");self.assertIn("Discovery Hub",row[1]);self.assertIn("video feeds",row[1]);self.assertNotIn("Provider found",row[1])
 def test_indo_movie_kept_metadata_gap_is_not_recorded_as_provider_no_match(self):
  db.upsert_media_item({"unique_key":"automatic","file_name":"automatic.mkv","_force_meta":True,"content_category":"indo_movie","metadata_source":"roxxy","has_metadata":0,"_lookup":{"provider":"roxxy","status":"kept"}})
  with db.get_connection() as c:
   row=c.execute("select status,message from media_process_events where media_id=? and stage='metadata' order by id desc limit 1",(self.ids[0],)).fetchone()
  self.assertEqual(row[0],"missing");self.assertIn("Roxxy",row[1]);self.assertNotIn("Provider found",row[1])
 def test_process_history_fallback_uses_source_supplied_metadata_message(self):
  with db.get_connection() as c:
   c.execute("update media_items set content_category='indo',has_metadata=0,metadata_source='indo_keyword_classifier' where id=?",(self.ids[1],));c.commit()
  events=db.get_media_process_history(self.ids[1])
  metadata=[e for e in events if e.get("stage")=="metadata"]
  self.assertEqual(len(metadata),1);self.assertIn("Discovery Hub",metadata[0]["message"])
 def test_backup_failure_fails_closed(self):
  with patch.object(lm,'create_backup',side_effect=OSError('disk full')):
   with self.assertRaises(OSError):lm.reset_metadata()
  with db.get_connection() as c:self.assertEqual(c.execute('select title from media_items where id=?',(self.ids[0],)).fetchone()[0],'automatic old')
 def test_restore_safety_backup_failure_does_not_modify_database(self):
  backup=lm.create_backup()
  with db.get_connection() as c:c.execute("update media_items set title='changed' where id=?",(self.ids[0],));c.commit()
  with patch.object(lm,'create_backup',side_effect=OSError('disk full')):
   with self.assertRaises(OSError):lm.restore_backup(backup['file_name'])
  with db.get_connection() as c:self.assertEqual(c.execute('select title from media_items where id=?',(self.ids[0],)).fetchone()[0],'changed')
 def test_conflicting_cache_refuses_restore(self):
  backup=lm.create_backup();Path(self.image).write_bytes(b'new-user-file')
  with self.assertRaisesRegex(ValueError,'differs'):lm.restore_backup(backup['file_name'])
  self.assertEqual(Path(self.image).read_bytes(),b'new-user-file')
 def test_corrupt_backup_refused(self):
  backup=lm.create_backup();p=os.path.join(db.BACKUP_DIR,backup['file_name'])
  with zipfile.ZipFile(p,'a') as z:z.writestr('cache/../../unexpected',b'bad')
  with self.assertRaises(ValueError):lm.restore_backup(backup['file_name'])
  with db.get_connection() as c:self.assertEqual(c.execute('select count(*) from media_items').fetchone()[0],5)
 def test_invalid_backup_path_refused(self):
  with self.assertRaises(ValueError):lm.restore_backup('../evil.zip')
 def test_recompute_series_titles_refreshes_stale_rows_and_protects_overrides(self):
  with db.get_connection() as c:
   rows=[
    ('spider','SPIDER-MAN.2002.1080p.BluRay.mkv','SPIDER-MAN.2002.1080p.BluRay.mkv','SPIDER','general_movie','filename_parser',0,0,None,None,None,None),
    ('xmen','X-MEN.2000.1080p.mkv','X-MEN.2000.1080p.mkv','X-MEN','general_movie','filename_parser',0,0,None,None,None,None),
    ('manual-title','old.mkv','old.mkv','X','general_movie','filename_parser',1,0,None,None,None,None),
    ('locked','old2.mkv','old2.mkv','X','general_movie','filename_parser',0,1,None,None,None,None),
    ('provider','Dune.mkv','Dune.mkv','DUNE','general_movie','tmdb',0,0,42,None,None,None),
    ('pack','01.mp4','01.mp4','Pack One','english_adult','none',0,0,None,None,1,1),
    ('site-rip','whatever.mp4','whatever.mp4','Old Rip','general_movie','none',0,0,None,None,None,None),
    ('meta','Old Show.mkv','Old Show.mkv','OLD','general_movie','filename_parser',0,0,None,None,None,None),
    ('indo','Film.mkv','Film.mkv','FILM','indo_movie','filename_parser',0,0,None,None,None,None),
    ('numeric','9-1-1.mkv','9-1-1.mkv',None,'general_movie','filename_parser',0,0,None,None,None,None),
   ]
   for u,fn,title,series,cat,src,manual,locked,tmdb,anilist,season,episode in rows:
    parent='Brand Site Rip' if u=='site-rip' else ('Brand Pack' if u=='pack' else '')
    c.execute("insert into media_items(unique_key,file_name,title,series_title,source_type,content_category,metadata_source,title_is_manual,classification_locked,tmdb_id,anilist_id,parent_name,season_num,episode_num,created_at,updated_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(u,fn,title,series,'local',cat,src,manual,locked,tmdb,anilist,parent,season,episode,'2026','2026'))
   c.commit()
  db.upsert_series_meta('general_movie', db.series_identity_key('general_movie','OLD'), display_title='Manual Display')
  preview=lm.recompute_series_titles_preview()
  self.assertEqual((preview['eligible'],preview['preserved'],preview['total']),(2,13,15))
  self.assertEqual({s['new'] for s in preview['samples']},{'SPIDER-MAN','9-1-1'})
  result=lm.recompute_series_titles()
  self.assertEqual(result['updated'],2);self.assertTrue(result['backup']['verified'])
  with db.get_connection() as c:
   rows={r[0]:r[1:] for r in c.execute('select unique_key,title,series_title from media_items')}
  self.assertEqual(rows['spider'],('SPIDER-MAN.2002.1080p.BluRay.mkv','SPIDER-MAN'))
  self.assertEqual(rows['numeric'],('9-1-1.mkv','9-1-1'))
  self.assertEqual(rows['xmen'][1],'X-MEN')
  self.assertEqual(rows['manual-title'][1],'X')
  self.assertEqual(rows['locked'][1],'X')
  self.assertEqual(rows['provider'][1],'DUNE')
  self.assertEqual(rows['pack'][1],'Pack One')
  self.assertEqual(rows['site-rip'][1],'Old Rip')
  self.assertEqual(rows['meta'][1],'OLD')
  self.assertEqual(rows['indo'][1],'FILM')
  self.assertEqual(lm.recompute_series_titles_preview()['eligible'],0)
  self.assertEqual(lm.recompute_series_titles()['updated'],0)
 def test_recompute_series_titles_backup_failure_fails_closed(self):
  with patch.object(lm,'create_backup',side_effect=OSError('disk full')):
   with self.assertRaises(OSError):lm.recompute_series_titles()
  with db.get_connection() as c:
   self.assertEqual(c.execute('select title from media_items where unique_key=?',('automatic',)).fetchone()[0],'automatic old')

class MaintenanceRouteTests(unittest.TestCase):
 def setUp(self):
  from flask import Flask
  import routes_admin
  from task_state import TASK_MGR
  self.manager=TASK_MGR
  if self.manager.status()['running']: self.manager.finish('Stopped fixture')
  self.app=Flask(__name__);self.app.register_blueprint(routes_admin.bp);self.client=self.app.test_client()
 def tearDown(self):
  if self.manager.status()['running']: self.manager.finish('Stopped fixture')
 def test_active_background_task_blocks_reset_without_calling_it(self):
  self.assertTrue(self.manager.start('batch_enrich','Running'))
  with patch.object(lm,'reset_metadata') as reset:
   response=self.client.post('/api/library-maintenance/reset',json={})
  self.assertEqual(response.status_code,409);reset.assert_not_called()
 def test_active_background_task_blocks_series_title_recompute(self):
  self.assertTrue(self.manager.start('batch_enrich','Running'))
  with patch.object(lm,'recompute_series_titles') as recompute:
   response=self.client.post('/api/library-maintenance/recompute-series-titles',json={})
  self.assertEqual(response.status_code,409);recompute.assert_not_called()
 def test_active_queue_blocks_reset_without_calling_it(self):
  with patch('routes_admin._maintenance_queues_idle',return_value=False),patch.object(lm,'reset_metadata') as reset:
   response=self.client.post('/api/library-maintenance/reset',json={})
  self.assertEqual(response.status_code,409);reset.assert_not_called();self.assertFalse(self.manager.status()['running'])
 def test_inflight_http_mutation_blocks_maintenance(self):
  started=threading.Event();release=threading.Event()
  @self.app.post('/fixture-block')
  def fixture_block():
   started.set();release.wait(5);return {'ok':True}
  def run():
   with self.app.test_client() as client: client.post('/fixture-block')
  thread=threading.Thread(target=run);thread.start()
  try:
   self.assertTrue(started.wait(5))
   with patch('routes_admin._maintenance_queues_idle',return_value=True),patch.object(lm,'reset_metadata') as reset:
    response=self.client.post('/api/library-maintenance/reset',json={})
   self.assertEqual(response.status_code,409);reset.assert_not_called()
  finally:
   release.set();thread.join(10)
  self.assertFalse(thread.is_alive())
 def test_maintenance_blocks_other_mutations(self):
  self.assertTrue(self.manager.start('library_maintenance','Working'))
  response=self.client.post('/api/db/reset-metadata',json={})
  self.assertEqual(response.status_code,409)

if __name__=='__main__':unittest.main()
