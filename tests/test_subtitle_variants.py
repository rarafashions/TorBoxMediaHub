import os,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
import database_manager as db
import media_payloads

class SubtitleVariantsTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.old={k:getattr(db,k) for k in ('DB_DIR','DB_PATH','CACHE_DIR','BACKUP_DIR','PLAYLIST_DIR')}
  db.DB_DIR=self.tmp.name; db.DB_PATH=os.path.join(self.tmp.name,'library.db'); db.CACHE_DIR=os.path.join(self.tmp.name,'cache'); db.BACKUP_DIR=os.path.join(self.tmp.name,'backups'); db.PLAYLIST_DIR=os.path.join(self.tmp.name,'playlists'); os.makedirs(db.CACHE_DIR,exist_ok=True); db.init_db()
  self.mid=db.upsert_media_item({'unique_key':'variant-test','file_name':'Example.mkv','title':'Example','source_type':'local','content_category':'general_movie','classification_status':'classified'})
  self.full=os.path.join(db.CACHE_DIR,'example.en.srt');Path(self.full).write_text('1\n00:00:01,000 --> 00:00:02,000\nHello world\n',encoding='utf8')
 def tearDown(self):
  for k,v in self.old.items():setattr(db,k,v)
  self.tmp.cleanup()
 def test_forced_then_full_keeps_both_and_primary_full(self):
  db.upsert_media_subtitle(self.mid,'en','embedded://stream/4','embedded',True,4,track_kind='forced')
  db.upsert_media_subtitle(self.mid,'en',self.full,'subtitledb',track_kind='full')
  tracks=db.get_media_subtitles(self.mid);self.assertEqual({r['track_kind'] for r in tracks},{'forced','full'})
  self.assertEqual(db.get_media_item(self.mid)['subtitle_path'],self.full)
  item=db.get_media_item(self.mid);media_payloads._attach_subtitle_track_summaries([item]);self.assertEqual({r['kind'] for r in item['subtitle_tracks']},{'forced','full'})
 def test_full_then_forced_keeps_full_primary(self):
  db.upsert_media_subtitle(self.mid,'en',self.full,'subtitledb',track_kind='full')
  db.upsert_media_subtitle(self.mid,'en','embedded://stream/4','embedded',True,4,track_kind='forced')
  self.assertEqual(len(db.get_media_subtitles(self.mid)),2);self.assertEqual(db.get_media_item(self.mid)['subtitle_path'],self.full)
 def test_same_kind_tracks_preserved_and_idempotent(self):
  second=os.path.join(db.CACHE_DIR,'second.en.srt');Path(second).write_text('1\n00:00:01,000 --> 00:00:02,000\nAnother version\n',encoding='utf8')
  db.upsert_media_subtitle(self.mid,'en',self.full,'local',track_kind='full')
  db.upsert_media_subtitle(self.mid,'en',second,'local',track_kind='full',preserve_existing=True)
  db.upsert_media_subtitle(self.mid,'en',second,'local',track_kind='full',preserve_existing=True)
  self.assertEqual({r['subtitle_path'] for r in db.get_media_subtitles(self.mid)},{self.full,second})
  self.assertEqual(db.get_media_item(self.mid)['subtitle_path'],self.full)
 def test_scanner_collects_all_embedded_tracks_in_same_language(self):
  import dual_subtitle_engine as dual
  import json
  from types import SimpleNamespace
  streams={'streams':[{'index':2,'tags':{'language':'eng'}},{'index':3,'tags':{'language':'eng'}},{'index':4,'tags':{'language':'eng'},'disposition':{'forced':1}}]}
  with patch.object(dual.platform_support,'resolve_executable',return_value='ffprobe'), patch.object(dual.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(streams))):
   tracks=dual.scan_embedded_tracks('synthetic')
  self.assertEqual([r['stream_index'] for r in tracks],[2,3,4])
 def test_preserving_scanner_adds_different_kind_without_overwriting(self):
  db.upsert_media_subtitle(self.mid,'en',self.full,'subtitledb',track_kind='full')
  db.upsert_media_subtitle(self.mid,'en','embedded://stream/4','embedded',True,4,track_kind='forced',preserve_existing=True)
  self.assertEqual({x['track_kind'] for x in db.get_media_subtitles(self.mid)},{'full','forced'})
  self.assertEqual(db.get_media_item(self.mid)['subtitle_path'],self.full)
 def test_existing_selected_track_survives_full_track_added(self):
  db.upsert_media_subtitle(self.mid,'en','embedded://stream/4','embedded',True,4,track_kind='forced')
  with db.get_connection() as conn:
   conn.execute("update media_items set has_subtitle=1,subtitle_path=?,subtitle_lang='en',subtitle_source='embedded' where id=?",('embedded://stream/4',self.mid));conn.commit()
  db.upsert_media_subtitle(self.mid,'en',self.full,'subtitledb',track_kind='full')
  self.assertEqual(db.get_media_item(self.mid)['subtitle_path'],'embedded://stream/4')
  self.assertEqual({x['track_kind'] for x in db.get_media_subtitles(self.mid)},{'forced','full'})
 def test_batch_keeps_forced_track_and_adds_full(self):
  import library_workers as worker
  import subtitle_engine as se
  from task_state import TASK_MGR
  db.upsert_media_subtitle(self.mid,'en','embedded://stream/4','embedded',True,4,track_kind='forced')
  db.save_subtitle_preferences(False)
  with patch.object(worker.dual_subs,'scan_item_subtitles',return_value=[]), patch.object(se,'_search_external_subtitle',return_value=(self.full,'en','subtitledb')):
   self.assertTrue(TASK_MGR.start('batch_subtitle','Synthetic test'))
   worker._batch_subtitle_worker()
  self.assertFalse(TASK_MGR.status()['running'])
  self.assertEqual({r['track_kind'] for r in db.get_media_subtitles(self.mid)},{'forced','full'})
 def test_web_player_can_serve_full_and_forced_by_kind(self):
  from flask import Flask
  import routes_media
  video=Path(self.tmp.name)/'fixture.mp4';video.write_bytes(b'video')
  forced=Path(self.tmp.name)/'forced.srt';forced.write_text('1\n00:00:01,000 --> 00:00:02,000\nForced only\n',encoding='utf8')
  with db.get_connection() as conn:conn.execute('update media_items set file_path=? where id=?',(str(video),self.mid));conn.commit()
  db.upsert_media_subtitle(self.mid,'en',str(forced),'local_sidecar',track_kind='forced')
  db.upsert_media_subtitle(self.mid,'en',self.full,'subtitledb',track_kind='full')
  app=Flask(__name__);app.register_blueprint(routes_media.bp);client=app.test_client()
  payload=client.get(f'/api/media/{self.mid}/web-stream-url').get_json()
  self.assertEqual({x['kind'] for x in payload['subtitles']},{'forced','full'})
  with patch.object(routes_media, '_srt_text_to_webvtt', media_payloads._srt_text_to_webvtt, create=True):
   results={x['kind']:client.get(x['vtt_url']).get_data(as_text=True) for x in payload['subtitles']}
  self.assertIn('Forced only',results['forced']);self.assertIn('Hello world',results['full'])
  self.assertEqual(client.get(f'/api/media/{self.mid}/subtitle-vtt/en?kind=other').status_code,400)
 def test_external_forced_variants_use_distinct_urls(self):
  from flask import Flask
  import routes_media
  video=Path(self.tmp.name)/'fixture-variants.mp4';video.write_bytes(b'video')
  first=Path(self.tmp.name)/'first.srt';first.write_text('1\n00:00:01,000 --> 00:00:02,000\nFirst forced\n',encoding='utf8')
  second=Path(self.tmp.name)/'second.srt';second.write_text('1\n00:00:01,000 --> 00:00:02,000\nSecond forced\n',encoding='utf8')
  with db.get_connection() as conn:conn.execute('update media_items set file_path=? where id=?',(str(video),self.mid));conn.commit()
  db.upsert_media_subtitle(self.mid,'en',self.full,'local',track_kind='full')
  db.upsert_media_subtitle(self.mid,'en',str(first),'local',track_kind='forced')
  db.upsert_media_subtitle(self.mid,'en',str(second),'local',track_kind='forced')
  app=Flask(__name__);app.register_blueprint(routes_media.bp);client=app.test_client()
  payload=client.get(f'/api/media/{self.mid}/web-stream-url').get_json()
  with patch.object(routes_media,'_srt_text_to_webvtt',media_payloads._srt_text_to_webvtt,create=True):
   forced=[client.get(x['vtt_url']).get_data(as_text=True) for x in payload['subtitles'] if x['kind']=='forced']
  self.assertEqual(len(forced),2);self.assertTrue(any('First forced' in x for x in forced));self.assertTrue(any('Second forced' in x for x in forced))
 def test_web_player_embedded_variant_remains_selectable(self):
  from flask import Flask
  import routes_media, builtin_inspection
  video=Path(self.tmp.name)/'fixture-embedded.mp4';video.write_bytes(b'video')
  with db.get_connection() as conn:conn.execute('update media_items set file_path=? where id=?',(str(video),self.mid));conn.commit()
  db.upsert_media_subtitle(self.mid,'en','embedded://stream/4','embedded',True,4,track_kind='forced')
  db.upsert_media_subtitle(self.mid,'en',self.full,'subtitledb',track_kind='full')
  app=Flask(__name__);app.register_blueprint(routes_media.bp);client=app.test_client()
  with patch.object(builtin_inspection,'read_inventory',return_value={'subtitles': []}), patch.object(builtin_inspection,'convert_supplied_subtitle',return_value='WEBVTT\n\nforced'):
   payload=client.get(f'/api/media/{self.mid}/web-stream-url').get_json()
   row=payload['built_in_subtitles'][0];self.assertIn('Forced',row['label']);self.assertIn('forced',client.get(row['vtt_url']).get_data(as_text=True))
 def test_migration_is_idempotent(self):
  db.upsert_media_subtitle(self.mid,'en','embedded://stream/4','embedded',True,4,track_kind='forced')
  db.upsert_media_subtitle(self.mid,'en',self.full,'subtitledb',track_kind='full');db.init_db();db.init_db()
  self.assertEqual(len(db.get_media_subtitles(self.mid)),2)
if __name__=='__main__':unittest.main()
