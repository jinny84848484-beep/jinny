"""Exact, pre-approved Ojirap opinion, separate from non-approval topic directives."""
import datetime as dt
import json
import os
import re
import unicodedata

import pipeline as p


class ViewpointPending(RuntimeError):
    pass


def hosted():
    return os.environ.get('OJIRAP_HOSTED_PRIVATE') == '1'


def read(day):
    try:
        if dt.date.fromisoformat(day).isoformat() != day:
            return {}
    except (ValueError, TypeError):
        return {}
    if hosted():
        # Do not read a checkout file here: in the hosted workflow it would be public.
        raw = os.environ.get('OJIRAP_VIEWPOINT_PACKET','')
        if len(raw.encode('utf-8')) > 6000:
            return {}
    else:
        folder = p.ROOT / 'directives' / 'ojirap' / 'viewpoints'
        path = folder / (day + '.json')
        if any(x.is_symlink() for x in (folder, folder.parent, folder.parent.parent, path)):
            return {}
        try:
            with path.open('rb') as f:
                raw = f.read(6001)
            if len(raw) > 6000:
                return {}
        except OSError:
            return {}
    try:
        data = json.loads(raw)
    except (ValueError,UnicodeError):
        return {}
    if (not isinstance(data, dict) or set(data) != {'day', 'approved_by', 'viewpoints'}
            or data['day'] != day or data['approved_by'] != 'CEO'):
        return {}
    rows = data['viewpoints']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2:
        return {}
    approved = {}
    for line in rows:
        if not isinstance(line, dict) or set(line) != {'topic_key', 'narration'}:
            return {}
        key, voice = line['topic_key'], line['narration']
        if (not isinstance(key, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{2,180}', key)
                or key in approved or not isinstance(voice, str) or not 8 <= len(voice) <= 135
                or voice.strip() != voice or not re.search('[가-힣]', voice)
                or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in voice)):
            return {}
        approved[key] = voice
    return approved


def exact(job, approved):
    voice = approved.get(job.get('topic_key'))
    return isinstance(voice, str) and [
        s.get('narration') for s in job.get('scenes', []) if s.get('kind') == 'opinion'
    ] == [voice]


def require_upload(job, day):
    if not exact(job, read(day)):
        raise ViewpointPending('owner_viewpoint_missing_or_changed: no public Ojirap upload')
