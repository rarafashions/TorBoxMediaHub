"""Retry failed built-in cloud inspections without deleting library data."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

import builtin_inspection as builtin
import database_manager as db
import subtitle_engine as subtitle
from task_state import TASK_MGR, TaskCancelled

logger = logging.getLogger(__name__)


def retry_failed_cloud_inspections(metadata_only=False):
    recovered = 0
    failed = 0
    metadata_recovered = 0
    try:
        with db.get_connection() as conn:
            rows = conn.execute(
                """SELECT m.id, i.result_json FROM media_items m
                   JOIN media_builtin_inspection i ON i.media_id=m.id
                   WHERE m.source_type='cloud'"""
            ).fetchall()
        candidates = []
        for row in rows:
            try:
                previous = json.loads(row['result_json'])
            except (ValueError, TypeError):
                continue
            has_missing_metadata = any(
                entry.get('status') != 'complete'
                for entry in previous.get('metadata_sidecars', [])
            )
            if has_missing_metadata or (not metadata_only and previous.get('status') != 'complete'):
                candidates.append((row['id'], previous))
        key = (db.get_settings().get('torbox_api_key') or '').strip()
        if not key:
            TASK_MGR.finish('Retry failed: TorBox API key is not configured.')
            return
        TASK_MGR.update(stage='Retrying cloud inspection', current=0, total=len(candidates),
                        message='Retrying previously unavailable built-in media data...')
        probe_total = sum(1 for _, previous in candidates
                          if not metadata_only and previous.get('status') != 'complete')
        TASK_MGR.begin_builtin_progress(len(candidates), totals={
            'cover': probe_total, 'metadata': len(candidates), 'subtitles': probe_total})

        def inspect(candidate):
            media_id, previous = candidate
            item = db.get_media_item(media_id)
            if not item:
                return False, False, {'status': 'failed'}
            needs_probe = not metadata_only and previous.get('status') != 'complete'
            result, target = builtin.inspect_cloud(item, key, timeout=25) if needs_probe else (None, None)
            did_recover = bool(result and result.get('status') == 'complete')
            if did_recover:
                result.setdefault('subtitles', []).extend(
                    row for row in previous.get('subtitles', [])
                    if row.get('source') == 'torbox_sidecar')
                result.setdefault('artwork', []).extend(
                    row for row in previous.get('artwork', [])
                    if row.get('source') == 'torbox_sidecar')
                result['metadata_sidecars'] = previous.get('metadata_sidecars', [])
            else:
                result = previous
            got_metadata = False
            for entry in result.get('metadata_sidecars', []):
                if entry.get('status') == 'complete':
                    continue
                content = builtin.fetch_torbox_file(item, entry.get('file_id'), key)
                parsed = builtin.parse_nfo_bytes(content) if content is not None else {'status': 'unavailable'}
                if parsed.get('status') == 'complete':
                    entry.update(parsed)
                    got_metadata = True
            if did_recover:
                existing = {(row['language'], row.get('track_kind') or 'full') for row in db.get_media_subtitles(media_id) if row.get('verified')}
                for track in builtin.compatible_tracks(result):
                    identity = (track['language'], track.get('track_kind') or 'full')
                    if identity in existing:
                        continue
                    db.upsert_media_subtitle(media_id, track['language'], track['subtitle_path'],
                                             track['subtitle_source'], is_embedded=True,
                                             stream_index=track.get('stream_index'), verified=True,
                                             track_kind=track.get('track_kind', 'full'), preserve_existing=True)
                    existing.add(identity)
                if not item.get('has_poster') and target:
                    builtin.cache_supplied_artwork(media_id, item, result, target, key)
            if did_recover:
                builtin.save_result(media_id, result)
            elif got_metadata:
                got_metadata = builtin.merge_metadata_sidecars(media_id, result.get('metadata_sidecars', []))
            return did_recover, got_metadata, result

        executor = ThreadPoolExecutor(max_workers=2)
        futures = {executor.submit(inspect, candidate): candidate for candidate in candidates}
        try:
            for done, future in enumerate(as_completed(futures), start=1):
                TASK_MGR.raise_if_cancelled()
                _, previous = futures[future]
                categories = ('cover', 'metadata', 'subtitles') if (
                    not metadata_only and previous.get('status') != 'complete') else ('metadata',)
                try:
                    success, meta, inspection = future.result()
                    recovered += int(success)
                    metadata_recovered += int(meta)
                    failed += int(not success and not meta)
                except Exception:
                    failed += 1
                    inspection = {'status': 'failed'}
                    logger.warning('Built-in cloud retry failed: %s', type(exc).__name__)
                TASK_MGR.record_builtin_inspection(inspection, categories=categories)
                TASK_MGR.update(current=done)
        except BaseException:
            for future in futures:
                future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            executor.shutdown(wait=True)
        TASK_MGR.finish(
            f'Retry completed: {recovered} media inspections and {metadata_recovered} metadata files recovered; '
            f'{failed} items remain unavailable or unchanged.'
        )
    except TaskCancelled:
        TASK_MGR.finish('Retry cancelled by user. Saved changes were kept.')
        raise
    except Exception as exc:
        logger.warning('Built-in cloud retry failed: %s', type(exc).__name__)
        TASK_MGR.finish('Retry failed. Previously saved library data was preserved.')
