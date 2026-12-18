"""Exact owner opinions and the native schedule’s distinct channel commentary."""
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


def unique_keys(pairs):
    parsed = {}
    for key, value in pairs:
        if key in parsed:
            raise ValueError('Duplicate key')
        parsed[key] = value
    return parsed


def valid_day(day):
    try:
        return dt.date.fromisoformat(day).isoformat() == day
    except (ValueError, TypeError):
        return False


def read(day):
    if not valid_day(day):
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
    packet_day, approved = parse(raw)
    return approved if packet_day == day else {}


def parse(raw):
    try:
        data = json.loads(raw, object_pairs_hook=unique_keys)
    except (ValueError, UnicodeError, RecursionError):
        return None, {}
    if (not isinstance(data, dict) or set(data) != {'day', 'approved_by', 'viewpoints'}
            or not valid_day(data['day']) or data['approved_by'] != 'CEO'):
        return None, {}
    rows = data['viewpoints']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2:
        return None, {}
    approved = {}
    for line in rows:
        if not isinstance(line, dict) or set(line) != {'topic_key', 'narration'}:
            return None, {}
        key, voice = line['topic_key'], line['narration']
        if (not isinstance(key, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{2,180}', key)
                or key in approved or not isinstance(voice, str) or not 8 <= len(voice) <= 135
                or voice.strip() != voice or not re.search('[가-힣]', voice)
                or any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} for c in voice)):
            return None, {}
        approved[key] = voice
    return data['day'], approved


def exact(job, approved):
    voice = approved.get(job.get('topic_key'))
    return isinstance(voice, str) and [
        s.get('narration') for s in job.get('scenes', []) if s.get('kind') == 'opinion'
    ] == [voice]


def require_upload(job, day):
    if not exact(job, read(day)):
        raise ViewpointPending('owner_viewpoint_missing_or_changed: no public Ojirap upload')

def hosted_packet(day):
    """The sticky secret is absent only when empty or demonstrably expired."""
    raw = os.environ.get('OJIRAP_VIEWPOINT_PACKET', '')
    if not raw:
        return 'absent', {}
    if len(raw.encode('utf-8')) > 6000 or not valid_day(day):
        return 'invalid', {}
    packet_day, approved = parse(raw)
    if len(approved) != 2 or packet_day is None or packet_day > day:
        return 'invalid', {}
    if packet_day < day:
        return 'absent', {}
    return 'approved', approved


def configured_channel_mode():
    return hosted() and (os.environ.get('OJIRAP_MISSING_VIEWPOINT_MODE') or 'channel_commentary') == 'channel_commentary'


def native_channel_mode():
    return os.environ.get('GITHUB_EVENT_NAME') == 'schedule' and configured_channel_mode()


CHANNEL_LABEL = '채널의 시선'
CHANNEL_TAKES = {
    'technology': '새 기능만큼, 처음 쓰는 사람도 차이를 알 수 있는 설명이 중요해 보입니다.',
    'entertainment': '화제성만 보지 말고, 실제로 어떤 선택지가 생기는지 살펴볼 만합니다.',
    'sports': '결과 한 줄보다, 그 과정에서 어떤 선택을 했는지 볼 만합니다.',
    'politics': '발표의 크기보다, 적용 조건과 확인할 수 있는 기준이 중요해 보입니다.',
    'science': '흥미로운 결과일수록, 어디까지 확인했고 무엇이 남았는지도 중요해 보입니다.',
    'culture': '새로운 볼거리만큼, 처음 접하는 사람에게도 문턱이 낮았으면 좋겠습니다.',
    'internet': '반응의 속도보다, 처음 나온 맥락을 놓치지 않는 게 중요해 보입니다.',
    'society': '안내가 나왔다는 것보다, 필요한 사람이 한눈에 이해할 수 있어야 한다고 봅니다.',
    'business': '발표 숫자보다, 실제로 바뀌는 조건을 한눈에 볼 수 있으면 좋겠습니다.',
    'film': '관객이 직접 고를 수 있도록, 보기 전에 필요한 정보부터 알려주면 좋겠습니다.',
    'music': '순위만이 아니라, 무엇이 새롭게 들리는지 볼 만하다고 생각합니다.',
}


def channel_line(category):
    voice = CHANNEL_TAKES.get(category)
    return '오늘의 오지랖, 채널의 시선입니다. ' + voice if voice else None


def channel_exact(job):
    line = channel_line(job.get('category'))
    scenes = [s for s in job.get('scenes', []) if s.get('kind') == 'opinion']
    return (line is not None and len(scenes) == 1 and scenes[0].get('narration') == line
            and scenes[0].get('headline') == CHANNEL_LABEL and scenes[0].get('body') == line
            and scenes[0].get('source_indices') == [])


def channel_commentary_allowed(day, *, backup_day=None):
    if native_channel_mode():
        return True
    return (backup_day == day and backup_day is not None
            and os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and os.environ.get('GITHUB_REF') == 'refs/heads/main'
            and configured_channel_mode())


def require_channel_upload(job, day, *, backup_day=None):
    if (not channel_commentary_allowed(day, backup_day=backup_day)
            or hosted_packet(day)[0] != 'absent'
            or not channel_exact(job)):
        raise ViewpointPending('channel_commentary_not_authorized: no public Ojirap upload')
