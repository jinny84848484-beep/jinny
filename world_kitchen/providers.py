"""World Kitchen — every outside connection in one place: OpenAI (text, images),
ElevenLabs (voice) and YouTube (channel check, duplicate check, scheduled upload).
Account, key or credit problems raise RuntimeError starting with ALARM (CEO alarm).
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .pipeline import TEMPLATE
from openai_billing_guard import billing_block_reason
from narration_budget import NarrationDeferred, assert_submission_day, quota_response

ALARM = 'CEO ALARM (World Kitchen connection/credits): '


class OpenAIQuotaDenied(RuntimeError):
    """A provider-reported OpenAI 429 billing or usage block."""

    def __init__(self, message, *, reason='insufficient_quota'):
        super().__init__(message)
        self.reason = reason


class ExternalReservationVerified(RuntimeError):
    """One usable, unmarked native reservation exactly fills the target slot."""


def http(url, data=None, headers=None, method=None, timeout=180):
    body = None
    if data is not None:
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        headers = {'Content-Type': 'application/json', **(headers or {})}
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get('Content-Type', '')
            return json.loads(raw.decode() or '{}') if 'json' in ctype or raw[:1] in (b'{', b'[') else raw
    except urllib.error.HTTPError as exc:
        raw_error = exc.read(65536)
        host = urllib.parse.urlparse(url).hostname
        if host == 'api.openai.com':
            billing_reason = billing_block_reason(host, exc.code, raw_error)
            if billing_reason:
                raise OpenAIQuotaDenied(ALARM + f'{host} HTTP {exc.code} billing_reason={billing_reason}', reason=billing_reason) from None
            if exc.code in (401, 403):
                raise RuntimeError(ALARM + f'{host} HTTP {exc.code} (authentication or permission)') from None
            raise RuntimeError(f'{host} HTTP {exc.code}') from None
        if host == 'api.elevenlabs.io':
            if quota_response(exc.code, raw_error):
                raise NarrationDeferred('provider_quota') from None
            raise RuntimeError(ALARM + f'{host} HTTP {exc.code}; check key, voice, or connection') from None
        detail = raw_error.decode(errors='replace')[:300]
        if exc.code in (401, 403) or 'insufficient_quota' in detail or 'quota_exceeded' in detail:
            raise RuntimeError(ALARM + 'HTTP ' + str(exc.code) + ' from ' + urllib.parse.urlparse(url).hostname
                               + ' (key, OAuth or credits): ' + detail[:160]) from None
        raise RuntimeError('HTTP ' + str(exc.code) + ' ' + url.split('?')[0] + ': ' + detail) from None


def openai_text(prompt, instructions, *, search):
    body = {'model': os.environ.get('OPENAI_MODEL', 'gpt-5.4'), 'instructions': instructions,
            'input': prompt, 'max_output_tokens': 6000, 'store': False}
    if search:
        body.update(tools=[{'type': 'web_search'}], tool_choice='required')
    else:
        body['text'] = {'format': {'type': 'json_object'}}
    data = http('https://api.openai.com/v1/responses', body, {'Authorization': 'Bearer ' + os.environ['OPENAI_API_KEY']})
    if data.get('status') != 'completed':
        raise RuntimeError('Incomplete OpenAI response')
    return '\n'.join(c.get('text', '') for item in data.get('output', []) for c in item.get('content', [])
                     if c.get('type') == 'output_text')


def openai_image(prompt, path):
    # The original gpt-image-1 model has been shut down. Keep an explicit size
    # and quality, with one output and no automatic high-cost retry.
    model = os.environ.get('KITCHEN_IMAGE_MODEL') or 'gpt-image-2.6-flare'
    body = {'model': model, 'prompt': prompt, 'size': '1024x1024',
            'quality': 'low' if model == 'gpt-image-2.6-flare' else 'medium', 'n': 1}
    if model == 'gpt-image-2.6-flare':
        body['complexity'] = 'low'
    data = http('https://api.openai.com/v1/images/generations', body,
                {'Authorization': 'Bearer ' + os.environ['OPENAI_API_KEY']}, timeout=240)
    item = (data.get('data') or [{}])[0]
    if not item.get('b64_json'):
        raise RuntimeError('Image generation returned no image')
    Path(path).write_bytes(base64.b64decode(item['b64_json']))


def tts(text, path):
    voice = urllib.parse.quote(os.environ['KITCHEN_VOICE_ID'], safe='')
    assert_submission_day()
    audio = http('https://api.elevenlabs.io/v1/text-to-speech/' + voice + '?output_format=mp3_44100_128',
                 {'text': text, 'model_id': os.environ.get('KITCHEN_TTS_MODEL', 'eleven_multilingual_v2'),
                  'language_code': 'ko', 'voice_settings': {'stability': 0.5, 'similarity_boost': 0.75}},
                 {'xi-api-key': os.environ['ELEVENLABS_API_KEY']}, 'POST')
    if not isinstance(audio, bytes) or len(audio) < 1000:
        raise RuntimeError('Narration audio missing')
    Path(path).write_bytes(audio)


def youtube_token():
    try:
        c = json.loads(os.environ['YOUTUBE_KITCHEN_OAUTH'])
    except ValueError:
        raise RuntimeError(ALARM + 'YOUTUBE_KITCHEN_OAUTH is not valid JSON') from None
    if not isinstance(c, dict):
        raise RuntimeError(ALARM + 'YOUTUBE_KITCHEN_OAUTH must be a JSON object')
    c = {k: v.strip() if isinstance(v, str) else v for k, v in c.items()}  # stray spaces from copy-paste
    missing = [k for k in ('channel_id', 'client_id', 'client_secret', 'refresh_token') if not c.get(k)]
    if missing:
        raise RuntimeError(ALARM + 'YOUTUBE_KITCHEN_OAUTH is missing ' + ', '.join(missing))
    if c['channel_id'] != TEMPLATE['channel_id']:
        raise RuntimeError(ALARM + 'stored OAuth is for a different channel')
    client_id = c['client_id']
    if not re.fullmatch(r'\d+-[0-9a-z]+\.apps\.googleusercontent\.com', client_id):
        # The client ID is not secret; show only its outline to locate a paste mistake.
        raise RuntimeError(ALARM + 'client_id looks wrong (length ' + str(len(client_id)) + ', starts '
                           + repr(client_id[:14]) + ', ends ' + repr(client_id[-27:]) + ')')
    if not c['client_secret'].startswith('GOCSPX-') or not c['refresh_token'].startswith('1//'):
        raise RuntimeError(ALARM + 'client_secret must start with GOCSPX- and refresh_token with 1//')
    body = urllib.parse.urlencode({'client_id': c['client_id'], 'client_secret': c['client_secret'],
                                   'refresh_token': c['refresh_token'], 'grant_type': 'refresh_token'}).encode()
    result = http('https://oauth2.googleapis.com/token', body, {'Content-Type': 'application/x-www-form-urlencoded'})
    token = result.get('access_token')
    if not token:
        raise RuntimeError(ALARM + 'YouTube OAuth refresh failed; reconnect the World Kitchen channel')
    mine = http('https://www.googleapis.com/youtube/v3/channels?part=id,contentDetails&mine=true',
                headers={'Authorization': 'Bearer ' + token})
    items = mine.get('items', [])
    if [x['id'] for x in items] != [TEMPLATE['channel_id']]:
        raise RuntimeError(ALARM + 'authenticated YouTube channel is not World Kitchen')
    return token, items[0]['contentDetails']['relatedPlaylists']['uploads']


def find_existing(token, uploads, code, *, publish_at=None):
    # A date marker is an exact standalone line, never a substring or QA marker.
    # The authenticated uploads playlist includes recent private/scheduled videos.
    matches = set()
    external = set()
    scanned = set()
    page_token = None
    seen_tokens = set()
    for _ in range(5 if publish_at is not None else 1):
        query = {'part': 'snippet', 'maxResults': 50, 'playlistId': uploads}
        if page_token:
            query['pageToken'] = page_token
        data = http('https://www.googleapis.com/youtube/v3/playlistItems?' + urllib.parse.urlencode(query),
                    headers={'Authorization': 'Bearer ' + token})
        if publish_at is not None and not isinstance(data.get('items'), list):
            raise RuntimeError('World Kitchen uploads inventory unreadable; inspect Studio before any upload')
        recent = set()
        marked_on_page = set()
        for item in data.get('items', []):
            snippet = item.get('snippet', {})
            video_id = snippet.get('resourceId', {}).get('videoId')
            if publish_at is not None:
                if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
                    raise RuntimeError('Invalid video ID in World Kitchen uploads inventory; inspect Studio')
                if video_id in scanned:
                    raise RuntimeError('Duplicate World Kitchen upload inventory entry; inspect Studio')
                scanned.add(video_id)
                recent.add(video_id)
            if code in {line.strip() for line in snippet.get('description', '').splitlines()}:
                if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
                    raise RuntimeError('Invalid video ID for existing World Kitchen marker; inspect Studio')
                matches.add(video_id)
                marked_on_page.add(video_id)
        if len(matches) > 1:
            raise RuntimeError('Duplicate World Kitchen date markers; inspect Studio before any upload')
        if publish_at is None:
            # Caller verifies exact channel, date, schedule and privacy before adopting.
            return next(iter(matches), None)
        if recent - marked_on_page:
            external.update(guard_unmarked_schedule(token, recent - marked_on_page, publish_at))
        page_token = data.get('nextPageToken')
        if page_token is None:
            if len(external) > 1 or (external and matches):
                raise RuntimeError('Multiple World Kitchen reservations on target day; inspect Studio')
            if external:
                raise ExternalReservationVerified('Unmarked World Kitchen private reservation at target time')
            return next(iter(matches), None)
        if not isinstance(page_token, str) or not page_token or page_token in seen_tokens:
            raise RuntimeError('World Kitchen uploads pagination unreadable; inspect Studio before any upload')
        seen_tokens.add(page_token)
    raise RuntimeError('World Kitchen uploads inventory exceeded 250 videos; inspect Studio before any upload')


def guard_unmarked_schedule(token, recent, publish_at):
    # A single batched, read-only status lookup for the same bounded recent uploads.
    response = http('https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id='
                    + ','.join(sorted(recent)), headers={'Authorization': 'Bearer ' + token})
    items = response.get('items', [])
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items) \
            or len(items) != len(recent) or {item.get('id') for item in items} != recent:
        raise RuntimeError('World Kitchen uploads status incomplete; inspect Studio before any upload')
    kst = ZoneInfo('Asia/Seoul')
    day = publish_at.astimezone(kst).date()
    exact = set()
    for item in items:
        channel = item.get('snippet', {}).get('channelId')
        if not channel:
            raise RuntimeError('World Kitchen upload channel unreadable; inspect Studio before any upload')
        if channel != TEMPLATE['channel_id']:
            continue
        status = item.get('status', {})
        privacy = status.get('privacyStatus')
        if privacy not in {'public', 'unlisted', 'private'}:
            raise RuntimeError('World Kitchen upload privacy unreadable; inspect Studio before any upload')
        scheduled = status.get('publishAt')
        if privacy != 'private' or scheduled is None:
            continue
        try:
            when = datetime.fromisoformat(scheduled.replace('Z', '+00:00'))
            if when.tzinfo is None:
                raise ValueError('timezone required')
        except (AttributeError, TypeError, ValueError):
            raise RuntimeError('World Kitchen publishAt unreadable; inspect Studio before any upload') from None
        if when.astimezone(kst).date() == day:
            detail = 'at target time' if when == publish_at else 'at a different time on target day'
            if when != publish_at or status.get('uploadStatus') not in {'uploaded', 'processed'}:
                raise RuntimeError(f'Unmarked World Kitchen private reservation {detail}; '
                                   'inspect Studio before any upload')
            exact.add(item['id'])
    return exact


def verify_reservation(video_id, token, code, publish_at):
    if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        raise RuntimeError('Invalid scheduled World Kitchen video ID')
    response = http('https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id=' + video_id,
                    headers={'Authorization': 'Bearer ' + token})
    items = response.get('items', [])
    if len(items) != 1:
        raise RuntimeError('World Kitchen reservation not yet readable; inspect Studio before retrying')
    item = items[0]
    snippet, status = item.get('snippet', {}), item.get('status', {})
    expected = publish_at.astimezone(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%M:%SZ')
    if (item.get('id') != video_id or snippet.get('channelId') != TEMPLATE['channel_id']
            or code not in {line.strip() for line in snippet.get('description', '').splitlines()}
            or status.get('privacyStatus') != 'private' or status.get('publishAt') != expected
            or status.get('uploadStatus') not in {'uploaded', 'processed'}):
        raise RuntimeError('World Kitchen reservation readback mismatch; inspect Studio before retrying')
    return {'verified_publish_at': expected, 'verified_privacy_status': 'private',
            'verified_upload_status': status['uploadStatus']}


def verify_private_test(video_id, token, code):
    if not isinstance(video_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        raise RuntimeError('Invalid private test video ID')
    data = http('https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id=' + video_id,
                headers={'Authorization': 'Bearer ' + token})
    items = data.get('items', [])
    if len(items) != 1:
        raise RuntimeError('Private test upload not yet readable; inspect Studio before retrying')
    item = items[0]
    snippet, status = item.get('snippet', {}), item.get('status', {})
    if (item.get('id') != video_id or snippet.get('channelId') != TEMPLATE['channel_id']
            or not snippet.get('title', '').startswith('[비공개 테스트] ')
            or code not in snippet.get('description', '').splitlines()
            or status.get('privacyStatus') != 'private' or status.get('publishAt')
            or status.get('uploadStatus') not in {'uploaded', 'processed'}):
        raise RuntimeError('Private QA readback mismatch; inspect Studio before retrying')
    return {'video_id': video_id, 'channel_id': snippet['channelId'], 'title': snippet['title'],
            'privacy_status': 'private', 'publish_at': None, 'upload_status': status['uploadStatus']}


def upload(video, episode, token, publish_at, *, private_test=False):
    if private_test:
        if publish_at is not None or not episode['title'].startswith('[비공개 테스트] '):
            raise RuntimeError('Private test requires a labeled fixture with no publish time')
    elif publish_at is None:
        raise RuntimeError('Production upload requires a scheduled publish time')
    size = video.stat().st_size
    body = {'snippet': {'title': episode['title'], 'description': episode['description'], 'categoryId': '26',
                        'defaultLanguage': 'ko', 'defaultAudioLanguage': 'ko'},
            'status': {'privacyStatus': 'private',
                       'selfDeclaredMadeForKids': False, 'containsSyntheticMedia': True}}
    if not private_test:
        body['status']['publishAt'] = publish_at.astimezone(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%M:%SZ')
    req = urllib.request.Request('https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status',
                                 data=json.dumps(body).encode(), method='POST',
                                 headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json; charset=UTF-8',
                                          'X-Upload-Content-Length': str(size), 'X-Upload-Content-Type': 'video/mp4'})
    with urllib.request.urlopen(req, timeout=60) as r:
        session = r.headers['Location']
    target = urllib.parse.urlparse(session)
    if target.scheme != 'https' or target.hostname not in {'www.googleapis.com', 'youtube.googleapis.com'}:
        raise RuntimeError('Unexpected upload host')
    result = http(session, video.read_bytes(), {'Authorization': 'Bearer ' + token, 'Content-Type': 'video/mp4',
                                                'Content-Length': str(size)}, 'PUT', timeout=600)
    if result.get('snippet', {}).get('channelId') != TEMPLATE['channel_id']:
        raise RuntimeError('Upload response channel mismatch')
    status = result.get('status', {})
    if status.get('privacyStatus') != 'private' or bool(status.get('publishAt')) == private_test:
        raise RuntimeError('Unexpected private upload schedule; check Studio')
    return result['id']
