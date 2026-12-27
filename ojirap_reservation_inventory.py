"""Bounded read-only inventory of the authenticated Ojirap channel's reservations."""
import re
from urllib.parse import urlencode

API = 'https://www.googleapis.com/youtube/v3/'
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
PLAYLIST_ID = re.compile(r'[A-Za-z0-9_-]{4,150}')
MAX_PAGES = 8


def scan(http, token, channel_id, release, parse_time, *, evening=None):
    """Return exact reservations; fail closed on ambiguous target-date inventory.

    ``release`` is the 08:00 KST morning slot. ``evening`` (the 18:00 KST slot,
    owner decision 2026-12-24) is also an exact, accepted slot when given.
    Any other time on the target date still stops the run.
    """
    slots = {release} if evening is None else {release, evening}
    def request(endpoint, **params):
        result = http(API + endpoint + '?' + urlencode(params),
                      headers={'Authorization':'Bearer '+token})
        if not isinstance(result, dict) or not isinstance(result.get('items'), list):
            raise RuntimeError('Ojirap YouTube reservation inventory response incomplete')
        return result

    mine = request('channels', part='id,contentDetails', mine='true',
                   fields='items(id,contentDetails/relatedPlaylists/uploads)')
    rows = mine['items']
    if len(rows) != 1 or rows[0].get('id') != channel_id:
        raise RuntimeError('Ojirap reservation inventory is not the configured channel')
    uploads = rows[0].get('contentDetails', {}).get('relatedPlaylists', {}).get('uploads')
    if not isinstance(uploads,str) or not PLAYLIST_ID.fullmatch(uploads):
        raise RuntimeError('Ojirap owned uploads playlist unavailable')
    matches, seen, tokens = set(), set(), set()
    page_token = None
    target_day = release.date()
    for _ in range(MAX_PAGES):
        params = {'part':'contentDetails','playlistId':uploads,'maxResults':50,
                  'fields':'nextPageToken,items(contentDetails/videoId)'}
        if page_token is not None:
            params['pageToken'] = page_token
        page = request('playlistItems', **params)
        ids = [row.get('contentDetails', {}).get('videoId') for row in page['items']]
        if (len(ids) > 50 or any(not isinstance(i,str) or not VIDEO_ID.fullmatch(i) for i in ids)
                or len(set(ids)) != len(ids) or seen.intersection(ids)):
            raise RuntimeError('Ojirap uploads inventory has missing or duplicate IDs')
        seen.update(ids)
        if ids:
            videos = request('videos', part='snippet,status', id=','.join(ids),
                             fields='items(id,snippet(channelId),status(privacyStatus,publishAt,uploadStatus))')
            observed = {}
            for item in videos['items']:
                vid = item.get('id')
                if vid in observed or item.get('snippet', {}).get('channelId') != channel_id:
                    raise RuntimeError('Ojirap reservation readback ID/channel mismatch')
                observed[vid] = item.get('status', {})
            if set(observed) != set(ids):
                raise RuntimeError('Ojirap reservation readback omitted owned uploads')
            for vid, status in observed.items():
                privacy = status.get('privacyStatus')
                stamp = status.get('publishAt')
                if privacy not in {'private','public','unlisted'} or not isinstance(status.get('uploadStatus'),str):
                    raise RuntimeError('Ojirap reservation visibility or upload status unreadable')
                if not stamp:
                    continue
                at = parse_time(stamp)
                if at is None:
                    raise RuntimeError('Ojirap reservation time unreadable')
                if at.astimezone(release.tzinfo).date() != target_day:
                    continue
                if at not in slots or privacy != 'private' or status['uploadStatus'] not in {'uploaded','processed'}:
                    raise RuntimeError(f'Ojirap {target_day} has an off-slot or unverified reservation; inspect Studio')
                matches.add(vid)
        page_token = page.get('nextPageToken')
        if page_token is None:
            return matches
        if not isinstance(page_token,str) or not page_token or page_token in tokens or not ids:
            raise RuntimeError('Ojirap uploads pagination did not establish a complete inventory')
        tokens.add(page_token)
    raise RuntimeError('Ojirap uploads inventory exceeds safety bound; inspect Studio')
