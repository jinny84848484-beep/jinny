"""Deterministic, channel-scoped upload checks; never authorizes publication.

Run before resumable insertion. Keep fingerprints in the trusted run ledger;
historical rows and manual Studio uploads without these fingerprints remain
subject to the existing identity, topic, channel and reservation guards.
"""
from __future__ import annotations

from datetime import date, datetime
import hashlib
from pathlib import Path
import re
import subprocess
import unicodedata

SCHEME = 'opening-rgb64x114-2fps-3s-v1'
MANUAL_POLICY = 'final-av-review-v1'
HEX = re.compile(r'[a-f0-9]{64}\Z')
CHANNEL = re.compile(r'UC[A-Za-z0-9_-]{22}\Z')
FRAME_BYTES = 64 * 114 * 3
OPENING_FRAMES = 6
GUARD_CODES = frozenset({'opening_fingerprint_unavailable', 'opening_fingerprint_incomplete',
                         'video_fingerprint_unavailable', 'content_guard_scope_invalid',
                         'duplicate_video_sha256', 'duplicate_same_day_title',
                         'duplicate_same_day_opening_3s'})


class ContentConflict(RuntimeError):
    """A stable code for reports; no title, media bytes or opinion is logged."""


def _digest(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def _date(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        return False


def _channel(value):
    return isinstance(value, str) and CHANNEL.fullmatch(value) is not None


def title_key(title):
    if not isinstance(title, str) or not title.strip():
        return None
    value = unicodedata.normalize('NFKC', title).casefold()
    value = ''.join(c for c in value if unicodedata.category(c) != 'Cf')
    value = ' '.join(value.split())
    # Ignore wrapping punctuation only. Keep internal decimal points, hyphens
    # and Korean spacing; 7.5 is not 75.
    value = value.strip(' \"\'“”‘’!?！？。.')
    return hashlib.sha256(value.encode('utf-8')).hexdigest() if value else None


def sha256_file(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def opening_key(video):
    """Hash six exact normalized samples at 0.0–2.5s; not perceptual matching."""
    try:
        result = subprocess.run(
            ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(Path(video).resolve()),
             '-map', '0:v:0', '-an', '-vf', 'fps=2,scale=64:114:flags=area,format=rgb24',
             '-frames:v', str(OPENING_FRAMES), '-f', 'rawvideo', '-'],
            capture_output=True, check=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        raise ContentConflict('opening_fingerprint_unavailable') from None
    if len(result.stdout) != FRAME_BYTES * OPENING_FRAMES:
        raise ContentConflict('opening_fingerprint_incomplete')
    return hashlib.sha256(result.stdout).hexdigest()


def make_evidence(video, *, day, channel_id, title):
    key = title_key(title)
    if not _date(day) or not _channel(channel_id) or key is None:
        raise ContentConflict('content_guard_scope_invalid')
    try:
        digest = sha256_file(video)
    except OSError:
        raise ContentConflict('video_fingerprint_unavailable') from None
    return {'day': day, 'channel_id': channel_id, 'video_sha256': digest,
            'title_key': key, 'opening_key': opening_key(video), 'opening_scheme': SCHEME}


def _matches(value, other):
    return _digest(value) and _digest(other) and value == other


def check_title(*, day, channel_id, title, previous):
    """A duplicate title is knowable before spending on rendering or narration."""
    key = title_key(title)
    if not _channel(channel_id) or not _date(day) or key is None:
        raise ContentConflict('content_guard_scope_invalid')
    if any(isinstance(row, dict) and row.get('day') == day
           and row.get('channel_id') == channel_id and _matches(row.get('title_key'), key)
           for row in previous):
        raise ContentConflict('duplicate_same_day_title')


def ojirap_history(ledger):
    """Read only verified or submitted-by-this-run identity rows, not job drafts."""
    rows = list(ledger.get('publications', ()))
    for record in ledger.get('days', {}).values():
        rows.extend(record.get('scheduled_uploads', ()))
    return [row['upload_content'] for row in rows
            if isinstance(row, dict) and row.get('video_id')
            and isinstance(row.get('upload_content'), dict)
            and row.get('channel_id') == row['upload_content'].get('channel_id')]


def kitchen_history(ledger, channel_id):
    """The dedicated ledger belongs to one channel; legacy file hashes still count."""
    rows = []
    for old_day, row in ledger.items():
        if not isinstance(row, dict) or row.get('status') not in {'scheduled', 'found_existing'} or not row.get('video_id'):
            continue
        evidence = row.get('upload_content')
        if isinstance(evidence, dict):
            if evidence.get('day') == old_day and evidence.get('channel_id') == channel_id:
                rows.append(evidence)
        elif _digest(row.get('video_sha256')):
            rows.append({'day': old_day, 'channel_id': channel_id, 'video_sha256': row['video_sha256']})
    return rows


def check(*, evidence, previous):
    """Block exact duplicates ahead of upload; absent legacy hashes are unknown."""
    cid, day = evidence.get('channel_id'), evidence.get('day')
    if not _channel(cid) or not _date(day) or not all(
            _digest(evidence.get(k)) for k in ('video_sha256', 'title_key', 'opening_key')
    ) or evidence.get('opening_scheme') != SCHEME:
        raise ContentConflict('content_guard_scope_invalid')
    same_file = same_title = same_opening = False
    for row in previous:
        if not isinstance(row, dict) or row.get('channel_id') != cid:
            continue
        same_file |= _matches(row.get('video_sha256'), evidence['video_sha256'])
        if row.get('day') != day:
            continue
        same_title |= _matches(row.get('title_key'), evidence['title_key'])
        same_opening |= row.get('opening_scheme') == SCHEME and _matches(
            row.get('opening_key'), evidence['opening_key'])
    # Proven duplicate evidence wins over a lower-priority conflict regardless
    # of ledger ordering. There is no emergency duplicate bypass.
    if same_file:
        raise ContentConflict('duplicate_video_sha256')
    if same_title:
        raise ContentConflict('duplicate_same_day_title')
    if same_opening:
        raise ContentConflict('duplicate_same_day_opening_3s')


def reusable_final_qa(artifact, *, evidence, input_sha256, approved_reviewers, now):
    """Return true only for a previously trusted, exact-scope human QA receipt.

    The operator first gets the receipt from an authenticated private source.
    Never pass approval embedded in creator output, a public ledger, a
    preliminary review or an arbitrary uploaded JSON. This function only
    avoids listening/visual review again for unchanged bytes; it does not
    waive channel/date, editorial, content-duplication or delivery checks.
    """
    if not isinstance(artifact, dict) or not isinstance(evidence, dict):
        return False
    if (not _date(evidence.get('day')) or not _channel(evidence.get('channel_id'))
            or artifact.get('policy') != MANUAL_POLICY or artifact.get('status') != 'PASS_FINAL'
            or artifact.get('day') != evidence['day']
            or artifact.get('channel_id') != evidence['channel_id']
            or not _matches(artifact.get('video_sha256'), evidence.get('video_sha256'))
            or not _matches(artifact.get('input_sha256'), input_sha256)
            or not isinstance(artifact.get('reviewer'), str)
            or artifact['reviewer'] not in approved_reviewers
            or artifact.get('listening_reviewed') is not True
            or artifact.get('visual_reviewed') is not True
            or artifact.get('issues') != []):
        return False
    try:
        checked = datetime.fromisoformat(artifact['checked_at'])
        return checked.tzinfo is not None and 0 <= (now - checked).total_seconds() <= 36 * 3600
    except (KeyError, ValueError, TypeError):
        return False
