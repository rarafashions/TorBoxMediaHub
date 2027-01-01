import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import builtin_inspection as builtin
import database_manager as db
import series_folder_repair as repair


class FolderSeriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.old = {k: getattr(db,k) for k in ('DB_DIR','DB_PATH','BACKUP_DIR','CACHE_DIR','PLAYLIST_DIR')}
        db.DB_DIR = str(root/'database'); db.DB_PATH = str(root/'database'/'test.db')
        db.BACKUP_DIR = str(root/'backup'); db.CACHE_DIR = str(root/'cache'); db.PLAYLIST_DIR = str(root/'playlists')
        db.init_db()

    def tearDown(self):
        for k,v in self.old.items(): setattr(db,k,v)
        self.tmp.cleanup()

    def insert(self, **overrides):
        values = dict(unique_key='x', source_type='local', file_name='a.mp4',
                      file_path='', parent_name='', title='a.mp4', content_category='english_adult',
                      metadata_source='none', created_at='2026', updated_at='2026')
        values.update(overrides)
        with db.get_connection() as c:
            cols = ','.join(values); placeholders=','.join('?' for _ in values)
            cur=c.execute(f'INSERT INTO media_items({cols}) VALUES({placeholders})',tuple(values.values()))
            c.commit(); return cur.lastrowid

    def test_markers_and_local_mother_folder_group(self):
        for marker in ('Site Rip', 'Sites Rip', 'videos_pack'):
            self.assertTrue(db._pack_is_site_rip('Fixture '+marker))
            folder=Path(self.tmp.name)/('Fixture '+marker)
            for n in range(3):
                self.insert(unique_key=marker+str(n),file_name=f'{n+1:03}.mp4',
                            file_path=str(folder/'Episodes'/f'{n+1:03}.mp4'),
                            parent_name='Episodes')
        with db.get_connection() as c:
            db.consolidate_series_groups(c);c.commit()
            groups=c.execute("select count(distinct series_title),count(distinct episode_num),count(*) from media_items group by parent_name").fetchone()
            self.assertEqual(tuple(groups),(1,3,9))

    def test_local_marked_movie_folder_is_grouped_as_pack(self):
        folder = Path(self.tmp.name) / "Movie Pack Site Rip"
        for n in range(3):
            self.insert(
                unique_key=f"movie-pack-{n}", source_type="local",
                file_name=f"{n + 1:03}.mp4", title=f"{n + 1:03}",
                file_path=str(folder / f"{n + 1:03}.mp4"),
                parent_name=folder.name, content_category="general_movie",
            )
        with db.get_connection() as c:
            db.consolidate_series_groups(c)
            c.commit()
            rows = c.execute(
                "select title, series_title, content_category, season_num, episode_num"
                " from media_items order by id"
            ).fetchall()
        self.assertEqual({row["series_title"] for row in rows}, {"Movie Pack"})
        self.assertEqual({row["title"] for row in rows}, {"Movie Pack"})
        # Pack numbering is not a TV-show classification. The explicit
        # general_movie category must survive the grouping pass.
        self.assertEqual({row["content_category"] for row in rows}, {"general_movie"})
        self.assertEqual([row["episode_num"] for row in rows], [1, 2, 3])

    def test_same_named_local_folder_in_separate_paths_is_not_combined_during_numbering(self):
        for place in ('one','two'):
            for n in range(3):
                self.insert(unique_key=place+str(n),file_name=f'{n+1:03}.mp4',
                            file_path=str(Path(self.tmp.name)/place/'Fixture videos_pack'/f'{n+1:03}.mp4'))
        with db.get_connection() as c:
            db.consolidate_series_groups(c);c.commit()
            self.assertEqual(c.execute('select count(distinct episode_num) from media_items').fetchone()[0],3)

    def test_path_scoped_cloud_art_and_sidecars(self):
        files=[
            {'name':'folder.jpg','relative_path':'Pack/folder.jpg'},
            {'name':'folder.jpg','relative_path':'Other/folder.jpg'},
            {'name':'cover.jpg','relative_path':'Pack/Episodes/cover.jpg'},
            {'name':'episode.srt','relative_path':'Other/episode.srt'},
            {'name':'episode.srt','relative_path':'Pack/Episodes/episode.srt'},
            {'name':'evil.jpg','relative_path':'Pack/../evil.jpg'},
        ]
        found=builtin.supplied_files('episode.mp4',files,r'Pack\Episodes\episode.mp4')
        self.assertEqual([x['relative_path'] for x in found['artwork']],['Pack/folder.jpg','Pack/Episodes/cover.jpg'])
        self.assertEqual([x['relative_path'] for x in found['subtitles']],['Pack/Episodes/episode.srt'])

    def test_local_mother_artwork_and_manual_poster_guard(self):
        folder=Path(self.tmp.name)/'Fixture videos_pack'; ep=folder/'Episodes';ep.mkdir(parents=True)
        poster=folder/'folder.jpg';poster.write_bytes(b'\xff\xd8\xff'+b'x'*1600)
        video=ep/'001.mp4';video.write_bytes(b'fixture')
        found=builtin.supplied_files(video.name,builtin.local_files(str(video)))
        self.assertEqual([x['path'] for x in found['artwork']],[str(poster)])
        mid=self.insert(unique_key='cover',file_path=str(video),file_name=video.name)
        item=db.get_media_item(mid)
        self.assertTrue(builtin.cache_supplied_artwork(mid,item,{'artwork':[dict(found['artwork'][0],source='local_sidecar')]},str(video)))
        self.assertEqual(db.get_media_item(mid)['local_poster_path'],str(poster))
        with db.get_connection() as c:
            c.execute('update media_items set poster_is_manual=1 where id=?',(mid,));c.commit()
        self.assertFalse(builtin.cache_supplied_artwork(mid,db.get_media_item(mid),{'artwork':[dict(found['artwork'][0],source='local_sidecar')]},str(video)))

    def test_distinct_cloud_folders_under_same_parent_are_not_merged(self):
        for folder in ("Alpha", "Beta"):
            for n in range(1, 4):
                self.insert(unique_key=folder+str(n), source_type="cloud",
                    torbox_kind="torrent", torbox_item_id="12", parent_name="Master site rip",
                    file_name=f"{n:03}.mp4", cloud_relative_path=f"Master/{folder}/Episodes/{n:03}.mp4")
        with db.get_connection() as c:
            db.consolidate_series_groups(c); c.commit()
            rows=c.execute("select series_title,count(*),count(distinct episode_num) from media_items group by series_title order by series_title").fetchall()
            self.assertEqual([tuple(r) for r in rows],[("Alpha",3,3),("Beta",3,3)])
            self.assertEqual(db.cloud_series_folder("Master/Alpha/Season 01/001.mp4"), "master/alpha")

    def test_correction_backup_first_and_stale_review(self):
        import library_maintenance as maintenance
        mid=self.insert(unique_key="candidate",source_type="cloud",parent_name="Massage Czech site rip",
            content_category="tv_show",metadata_source="tmdb",tmdb_id=123,has_metadata=1)
        preview=maintenance.repair_series_preview()[0]
        with patch.object(maintenance,"create_backup",side_effect=OSError("disk full")):
            with self.assertRaises(OSError): maintenance.repair_series_selected(preview["source"],preview["fingerprint"])
        with db.get_connection() as c:
            self.assertEqual(c.execute("select tmdb_id from media_items where id=?",(mid,)).fetchone()[0],123)
        with db.get_connection() as c:
            c.execute("update media_items set classification_locked=1 where id=?",(mid,));c.commit()
        with self.assertRaisesRegex(ValueError,"review changed"):
            maintenance.repair_series_selected(preview["source"],preview["fingerprint"])
        with db.get_connection() as c:
            self.assertEqual(c.execute("select tmdb_id from media_items where id=?",(mid,)).fetchone()[0],123)
        self.assertTrue(maintenance.list_backups()[0]["file_name"])

    def test_correction_success_creates_verified_backup(self):
        import library_maintenance as maintenance
        mid=self.insert(unique_key="candidate",source_type="cloud",parent_name="Massage Czech site rip",
            content_category="tv_show",metadata_source="tmdb",tmdb_id=123,has_metadata=1)
        preview=maintenance.repair_series_preview()[0]
        result=maintenance.repair_series_selected(preview["source"],preview["fingerprint"])
        self.assertTrue(result["backup"]["verified"])
        self.assertEqual((result["classified"],result["metadata_reset"]),(1,1))
        with db.get_connection() as c:
            row=c.execute("select content_category,tmdb_id from media_items where id=?",(mid,)).fetchone()
            self.assertEqual(tuple(row),("english_adult",None))

    def test_selective_repair_respects_locked_and_manual_cover(self):
        common=dict(source_type='cloud',parent_name='Massage Czech site rip',content_category='tv_show',
                    metadata_source='tmdb',tmdb_id=123,has_metadata=1,poster_source='tmdb',
                    poster_url='https://example.test/unrelated.jpg',local_poster_path='fake')
        one=self.insert(unique_key='one',**common)
        locked=self.insert(unique_key='locked',classification_locked=1,**common)
        manual=self.insert(unique_key='manual',poster_is_manual=1,**common)
        with db.get_connection() as c:
            entries={r['id']:r for r in repair.preview(c)}
            self.assertTrue(entries[locked]['protected'])
            with self.assertRaises(ValueError): repair.apply_selected(c,[one,locked])
            self.assertEqual(c.execute('select tmdb_id from media_items where id=?',(one,)).fetchone()[0],123)
            result=repair.apply_selected(c,[one,manual])
            self.assertEqual(result,{'classified':2,'metadata_reset':2,'poster_reset':1,'grouped':0})
            rows={r['id']:dict(r) for r in c.execute('select * from media_items')}
            self.assertIsNone(rows[one]['tmdb_id']);self.assertIsNone(rows[one]['poster_url'])
            self.assertEqual(rows[manual]['poster_url'],'https://example.test/unrelated.jpg')
            self.assertEqual(rows[locked]['tmdb_id'],123)
            c.rollback()
            self.assertEqual(c.execute('select tmdb_id from media_items where id=?',(one,)).fetchone()[0],123)

if __name__ == '__main__': unittest.main()
