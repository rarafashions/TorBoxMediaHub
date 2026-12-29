"""Inventory metadata, artwork and subtitle streams supplied with a video."""
import json
import os
import re
import subprocess
import time

import platform_support

SUBTITLE_EXTENSIONS = {'.srt', '.ass', '.ssa', '.vtt', '.sub', '.sup', '.smi', '.ttml'}
ART_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp'}
METADATA_EXTENSIONS = {'.nfo'}


def inspect_target(target, timeout=20):
    executable = platform_support.resolve_executable('ffprobe')
    if not executable:
        return {'status': 'unavailable', 'reason': 'ffprobe unavailable'}
    try:
        result = subprocess.run(
            [executable, '-v', 'error', '-show_format', '-show_streams',
             '-of', 'json', target], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
        )
        if result.returncode:
            # Keep signed URLs and provider output out of stored inventory.
            error = str(result.stderr or '').lower()
            if 'invalid data' in error:
                reason = 'Media data could not be read'
            elif 'http error 403' in error or 'server returned 403' in error:
                reason = 'Cloud stream access was denied or expired'
            elif 'http error 404' in error or 'server returned 404' in error:
                reason = 'Cloud stream was not found'
            elif 'http error 429' in error or 'server returned 429' in error:
                reason = 'Cloud service rate limit reached'
            elif 'timed out' in error:
                reason = 'Media probe timed out'
            else:
                reason = 'Media probe failed'
            return {'status': 'failed', 'reason': reason}
        payload = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        return {'status': 'failed', 'reason': 'Media probe timed out'}
    except (OSError, ValueError):
        return {'status': 'failed', 'reason': 'Media probe could not be read'}
    fmt = payload.get('format') or {}
    metadata = {k: v for k, v in (fmt.get('tags') or {}).items()
                if str(k).lower() in {'title', 'artist', 'album', 'date', 'year', 'comment', 'description', 'genre'}}
    try:
        duration = max(0, float(fmt.get('duration') or 0))
    except (TypeError, ValueError):
        duration = 0
    tracks, artwork = [], []
    for stream in payload.get('streams') or []:
        tags = stream.get('tags') or {}
        if stream.get('codec_type') == 'subtitle':
            tracks.append({'source': 'embedded', 'stream_index': stream.get('index'),
                           'language': tags.get('language') or 'und',
                           'title': tags.get('title') or '',
                           'codec': stream.get('codec_name') or '',
                           'forced': bool((stream.get('disposition') or {}).get('forced')),
                           'default': bool((stream.get('disposition') or {}).get('default'))})
        filename = str(tags.get('filename') or tags.get('FILENAME') or '')
        is_image_attachment = (stream.get('codec_type') == 'attachment'
                               and os.path.splitext(filename.lower())[1] in ART_EXTENSIONS)
        if (stream.get('disposition') or {}).get('attached_pic') or is_image_attachment:
            artwork.append({'source': 'embedded', 'stream_index': stream.get('index'),
                            'name': filename, 'codec': stream.get('codec_name') or ''})
    return {'status': 'complete', 'metadata': metadata, 'duration_seconds': duration,
            'subtitles': tracks, 'artwork': artwork}


def inspect_cloud(item, api_key, timeout=20):
    """Retry with fresh links and a longer bounded delay for rate limits."""
    import time
    import subtitle_engine
    result = {'status': 'unavailable', 'reason': 'Cloud stream unavailable'}
    target = None
    for attempt in range(3):
        limited = result.get('reason') == 'Cloud service rate limit reached'
        if attempt == 2 and not limited:
            break
        if attempt:
            time.sleep((5 if attempt == 1 else 10) if limited else 1)
        target = subtitle_engine._get_torbox_temp_stream_url(item, api_key)
        result = inspect_target(target, timeout=timeout) if target else {
            'status': 'unavailable', 'reason': 'Cloud stream unavailable'}
        if target and result.get('reason') == 'Media probe timed out':
            # A bounded relay can recover sources where FFmpeg's HTTPS range
            # reads stall despite the upstream server supporting ranges.
            from builtin_cover_proxy import cover_range_proxy
            try:
                with cover_range_proxy(target) as local_target:
                    relayed = inspect_target(local_target, timeout=timeout)
                if relayed.get('status') == 'complete':
                    return relayed, target
            except (OSError, ValueError):
                pass
        if result.get('status') == 'complete' or result.get('reason') == 'ffprobe unavailable':
            break
    return result, target

def supplied_files(video_name, files, video_relative_path=None):
    """Match sidecars within a known folder; permit named parent-folder art."""
    import posixpath

    def normalized(value):
        parts = str(value or "").replace("\\", "/").strip("/").split("/")
        if any(part in (".", "..") for part in parts):
            return ""
        return "/".join(part for part in parts if part).lower()

    video = normalized(video_relative_path or video_name)
    stem = posixpath.splitext(posixpath.basename(video))[0]
    video_dir = posixpath.dirname(video)
    result = {'subtitles': [], 'artwork': [], 'metadata': []}
    for entry in files:
        path = normalized(entry.get('relative_path') or entry.get('name') or '')
        if not path:
            continue
        basename = posixpath.basename(path)
        base, ext = posixpath.splitext(basename)
        entry_dir = posixpath.dirname(path)
        same_folder = entry_dir == video_dir
        if ext in METADATA_EXTENSIONS and same_folder and base == stem:
            result['metadata'].append(entry)
        elif ext in SUBTITLE_EXTENSIONS and same_folder and (base == stem or base.startswith(stem + '.')):
            result['subtitles'].append(entry)
        elif ext in ART_EXTENSIONS:
            same_video = same_folder and base == stem
            folder_art = base in ('poster', 'folder', 'cover') and (
                same_folder or (video_dir and entry_dir == posixpath.dirname(video_dir)))
            if same_video or folder_art:
                result['artwork'].append(entry)
    return result


def local_files(video_path):
    folder = os.path.dirname(video_path)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    entries = [{'name': name, 'path': os.path.join(folder, name)}
               for name in names if os.path.isfile(os.path.join(folder, name))]
    # One marked mother folder may hold shared art for episode subfolders.
    parent = os.path.dirname(folder)
    marker = re.sub(r"[^a-z0-9]+", " ", os.path.basename(parent).lower())
    if re.search(r"(?:^|\s)(?:sites?\s*rip|videos?\s*pack)(?:$|\s)", marker):
        try:
            for name in os.listdir(parent):
                base, ext = os.path.splitext(name.lower())
                path = os.path.join(parent, name)
                if base in ('poster', 'folder', 'cover') and ext in ART_EXTENSIONS and os.path.isfile(path):
                    entries.append({'name': name, 'path': path})
        except OSError:
            pass
    return entries


def compatible_tracks(result):
    # Preserve the existing player contract for English and Indonesian while
    # the full inventory retains every detected language and track.
    from dual_subtitle_engine import normalize_language
    tracks = []
    for track in result.get('subtitles', []):
        language = normalize_language(track.get('language') or '')
        if language:
            tracks.append({'language': language,
                           'subtitle_path': 'embedded://stream/' + str(track['stream_index']),
                           'subtitle_source': 'embedded', 'is_embedded': True,
                           'stream_index': track['stream_index'], 'verified': True,
                           'track_kind': 'forced' if track['forced'] else 'full'})
    return tracks


def save_result(media_id, result):
    import database_manager as db
    from datetime import datetime
    with db.get_connection() as conn:
        conn.execute(
            '''INSERT INTO media_builtin_inspection(media_id,inspected_at,result_json)
               VALUES(?,?,?) ON CONFLICT(media_id) DO UPDATE SET
               inspected_at=excluded.inspected_at,result_json=excluded.result_json
               WHERE ? = 1''',
            (media_id, datetime.now().isoformat(timespec='seconds'), json.dumps(result),
             int(result.get('status') == 'complete')),
        )
        conn.commit()


def read_nfo(path):
    try:
        if os.path.getsize(path) > 1024 * 1024:
            return {"status": "too_large"}
        with open(path, "rb") as handle:
            return parse_nfo_bytes(handle.read(1024 * 1024 + 1))
    except OSError:
        return {"status": "failed"}


def parse_nfo_bytes(content):
    import xml.etree.ElementTree as ET
    if len(content) > 1024 * 1024:
        return {'status': 'too_large'}
    declaration_probe = content.replace(b'\x00', b'').upper()
    if b'<!DOCTYPE' in declaration_probe or b'<!ENTITY' in declaration_probe:
        return {'status': 'failed'}
    try:
        root = ET.fromstring(content)
        values = {}
        for name in (
            'title', 'originaltitle', 'showtitle', 'season', 'episode',
            'sorttitle', 'year', 'plot', 'genre', 'director', 'studio', 'runtime',
        ):
            text = root.findtext(name)
            if text:
                values[name] = text.strip()[:4000]
        return {'status': 'complete', 'metadata': values}
    except ET.ParseError:
        if content.lstrip().startswith(b'<'):
            return {'status': 'failed'}
        try:
            text = content.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                text = content.decode('cp1252')
            except UnicodeDecodeError:
                return {'status': 'failed'}
        if not text.strip() or any(ord(char) < 32 and char not in "\r\n\t" for char in text):
            return {'status': 'failed'}
        return {'status': 'complete', 'metadata': {'notes': text.strip()[:4000]}}


def _fetch_torbox_file_once(item, file_id, api_key, max_bytes=1024 * 1024):
    # The remote address and each redirect must pass the existing public-host
    # guard and DNS pinning, and the response must fit within a strict bound.
    import dns_pin
    import metadata_engine
    import subtitle_engine
    from urllib.parse import urljoin
    source = dict(item, torbox_file_id=str(file_id))
    url = subtitle_engine._get_torbox_temp_stream_url(source, api_key)
    for _ in range(5):
        if not url or not metadata_engine._poster_url_is_public(url)[0]:
            return None
        response = None
        try:
            response = dns_pin.fetch_response(url, session=metadata_engine.HTTP_SESSION,
                        timeout=(5, 12), allow_redirects=False, stream=True, max_bytes=max_bytes)
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get('Location')
                url = urljoin(url, location) if location else None
                continue
            if response.status_code != 200:
                return None
            length = response.headers.get('Content-Length')
            if length and int(length) > max_bytes:
                return None
            chunks, total = [], 0
            for chunk in response.iter_content(65536):
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
            return b''.join(chunks)
        except (OSError, ValueError, TypeError):
            return None
        except Exception:
            # Network library exceptions must not expose temporary URLs.
            return None
        finally:
            if response is not None:
                response.close()
    return None



def fetch_torbox_file(item, file_id, api_key, max_bytes=1024 * 1024):
    """Retry transient cloud failures with a fresh link, never exposing it."""
    import time
    content = _fetch_torbox_file_once(item, file_id, api_key, max_bytes)
    if content is None:
        time.sleep(1)
        content = _fetch_torbox_file_once(item, file_id, api_key, max_bytes)
    return content

def extract_embedded_artwork(target, stream_index, cache_path, timeout=30):
    import tempfile
    executable = platform_support.resolve_executable('ffmpeg')
    if not executable or not isinstance(stream_index, int) or stream_index < 0:
        return None
    os.makedirs(cache_path, exist_ok=True)
    succeeded = False
    try:
        with tempfile.NamedTemporaryFile(dir=cache_path, suffix='.png', delete=False) as output:
            temporary = output.name
        process = subprocess.run([executable, '-v', 'error', '-y', '-i', target,
                                  '-map', '0:' + str(stream_index), '-frames:v', '1',
                                  '-fs', str(15 * 1024 * 1024), '-f', 'image2', temporary],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 timeout=timeout)
        if process.returncode or not os.path.isfile(temporary):
            return None
        if not 1500 < os.path.getsize(temporary) <= 15 * 1024 * 1024:
            return None
        with open(temporary, 'rb') as handle:
            if handle.read(8) != b'\x89PNG\r\n\x1a\n':
                return None
        succeeded = True
        return temporary
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        if not succeeded and 'temporary' in locals() and os.path.exists(temporary):
            os.remove(temporary)


def cache_supplied_artwork(media_id, item, inspection, target, api_key=''):
    import database_manager as db
    import metadata_engine
    import tempfile
    if item.get('has_poster') or item.get('poster_is_manual'):
        return False
    cache_dir = os.path.join(db.CACHE_DIR, 'posters')
    for artwork in inspection.get('artwork') or []:
        temporary = None
        try:
            if artwork.get('source') == 'embedded' and target:
                if item.get('source_type') == 'cloud':
                    # FFmpeg's direct HTTPS reads can stall even when range reads
                    # work. Relay this one source through a bounded local stream.
                    from builtin_cover_proxy import cover_range_proxy
                    try:
                        with cover_range_proxy(target) as local_target:
                            temporary = extract_embedded_artwork(local_target, artwork.get('stream_index'), cache_dir)
                    except (OSError, ValueError):
                        temporary = None
                else:
                    temporary = extract_embedded_artwork(target, artwork.get('stream_index'), cache_dir)
            elif artwork.get('source') == 'local_sidecar':
                path = artwork.get('path')
                if path and db._is_valid_poster_file(path):
                    if db.update_media_poster_state(media_id, local_poster_path=path,
                                                    status='found', source='built_in', only_if_missing=True):
                        return True
                continue
            elif artwork.get('source') == 'torbox_sidecar':
                content = fetch_torbox_file(item, artwork.get('file_id'), api_key, max_bytes=15*1024*1024)
                image_type = metadata_engine._detect_poster_image(content) if content else None
                if not image_type or len(content) <= 1500:
                    continue
                os.makedirs(cache_dir, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=cache_dir, suffix=image_type[1], delete=False) as output:
                    output.write(content)
                    temporary = output.name
            if not temporary:
                continue
            # Keep the generated cache file independent of the original media.
            if db.update_media_poster_state(media_id, local_poster_path=temporary,
                                            status='found', source='built_in', only_if_missing=True):
                return True
        except (OSError, ValueError):
            pass
        if temporary and os.path.exists(temporary):
            os.remove(temporary)
    return False



def read_inventory(media_id):
    import database_manager as db
    with db.get_connection() as conn:
        row = conn.execute('SELECT result_json FROM media_builtin_inspection WHERE media_id=?',
                           (media_id,)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row['result_json'])
    except (TypeError, ValueError):
        return None


def convert_supplied_subtitle(item, track, api_key='', timeout=30):
    import tempfile
    import subtitle_engine
    executable = platform_support.resolve_executable('ffmpeg')
    if not executable:
        return None
    source = track.get('source')
    temporary_input = None
    try:
        if source == 'embedded':
            if item.get('source_type') == 'local':
                target = item.get('file_path') or ''
            else:
                target = subtitle_engine._get_torbox_temp_stream_url(item, api_key)
            index = track.get('stream_index')
            if not isinstance(index, int) or index < 0:
                return None
            mapping = ['-map', '0:' + str(index)]
        elif source == 'local_sidecar':
            target = os.path.realpath(track.get('path') or '')
            root = os.path.realpath(os.path.dirname(item.get('file_path') or ''))
            if not target or not os.path.isfile(target) or os.path.commonpath((target, root)) != root:
                return None
            mapping = []
        elif source == 'torbox_sidecar':
            content = fetch_torbox_file(item, track.get('file_id'), api_key, max_bytes=5*1024*1024)
            if content is None:
                return None
            extension = os.path.splitext(track.get('name') or '')[1].lower()
            if extension not in SUBTITLE_EXTENSIONS:
                return None
            with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as source_file:
                source_file.write(content)
                temporary_input = source_file.name
            target = temporary_input
            mapping = []
        else:
            return None
        if not target:
            return None
        with tempfile.TemporaryDirectory() as folder:
            output = os.path.join(folder, 'subtitle.vtt')
            process = subprocess.run(
                [executable, '-v', 'error', '-y', '-i', target, *mapping,
                 '-fs', str(5 * 1024 * 1024), '-f', 'webvtt', output], stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=timeout)
            if process.returncode or not os.path.isfile(output) or os.path.getsize(output) > 5*1024*1024:
                return None
            with open(output, 'rb') as result:
                return result.read()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    finally:
        if temporary_input and os.path.exists(temporary_input):
            os.remove(temporary_input)



def merge_metadata_sidecars(media_id, entries):
    """Merge successful NFO retries without replacing an existing probe result."""
    import database_manager as db
    from datetime import datetime
    updates = {str(row.get('file_id')): row for row in entries
               if row.get('status') == 'complete' and row.get('file_id') is not None}
    if not updates:
        return False
    with db.get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT result_json FROM media_builtin_inspection WHERE media_id=?',
                           (media_id,)).fetchone()
        if not row:
            return False
        try:
            current = json.loads(row['result_json'])
        except (TypeError, ValueError):
            return False
        changed = False
        for entry in current.get('metadata_sidecars', []):
            replacement = updates.get(str(entry.get('file_id')))
            if entry.get('status') != 'complete' and replacement:
                entry.update(replacement)
                changed = True
        if changed:
            conn.execute('UPDATE media_builtin_inspection SET result_json=?, inspected_at=? WHERE media_id=?',
                         (json.dumps(current), datetime.now().isoformat(timespec='seconds'), media_id))
            conn.commit()
        return changed
