"""Credit admission for regular Ojirap and Kitchen narration only.

Hosted Actions runners are disposable, so reserve before paid calls in one shared
GitHub CAS counter. Deliberately no script editing, credit purchase, or auto-retry
of ambiguous paid calls.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar

_RESERVED_DAY = ContextVar('narration_reserved_day', default=None)
COUNTER_PATH = 'state/narration-budget.json'
KST = dt.timezone(dt.timedelta(hours=9), 'KST')
# Price ceiling, not a billing quote. Flash/Turbo normally cost less via API.
SUPPORTED_MODELS = frozenset({'eleven_v4', 'eleven_v4_turbo', 'eleven_v3',
                              'eleven_multilingual_v2', 'eleven_flash_v2_5',
                              'eleven_turbo_v2_5', 'eleven_flash_v2', 'eleven_turbo_v2'})
PROVIDER_CODES = frozenset({'quota_exceeded', 'insufficient_credits', 'insufficient_quota',
                            'character_limit_exceeded', 'usage_limit_exceeded'})
DEFER_REASONS = frozenset({'daily_cap', 'included_balance', 'unverified_balance',
                           'unsupported_model', 'production_day_closed', 'provider_quota'})


class NarrationDeferred(RuntimeError):
    """A verified reason why a narration must not start or continue."""

    def __init__(self, reason):
        if reason not in DEFER_REASONS:
            raise ValueError('Invalid narration budget reason')
        self.reason = reason
        message = ('Insufficient included credits; narration deferred: ' if reason == 'included_balance'
                   else 'Narration deferred: ')
        super().__init__(message + reason)


def configured_cap():
    value = os.environ.get('SHORTS_DAILY_TTS_CREDITS', '')
    if not value:
        return None  # legacy/additional modes continue their separately approved controls
    if not re.fullmatch(r'[1-9][0-9]{0,5}', value):
        raise RuntimeError('Invalid SHORTS_DAILY_TTS_CREDITS')
    return int(value)


def budget_units(model, parts):
    if not isinstance(model, str) or model not in SUPPORTED_MODELS:
        raise NarrationDeferred('unsupported_model')
    if not isinstance(parts, (list, tuple)) or not parts or any(not isinstance(text, str) or not text.strip() for text in parts):
        raise ValueError('Invalid paid TTS request text')
    # Count full input including v4 direction tags. UTF-16 is conservative for
    # non-BMP symbols relative to character counting; no discount is assumed.
    return sum(len(text.encode('utf-16-le')) // 2 for text in parts)


def included_balance(account):
    if not isinstance(account, dict):
        raise NarrationDeferred('unverified_balance')
    limit = account.get('character_limit')
    count = account.get('character_count')
    if type(limit) is not int or type(count) is not int or limit < 0 or count < 0:
        raise NarrationDeferred('unverified_balance')
    return max(0, limit - count)


def quota_response(status, body):
    if status not in (400, 401, 402, 403, 429):
        return False
    try:
        data = json.loads(body)
        detail = data['detail']
        return isinstance(detail, dict) and detail.get('status') in PROVIDER_CODES
    except (AttributeError, TypeError, ValueError, KeyError):
        return False


def production_day():
    return dt.datetime.now(KST).date().isoformat()


def assert_same_day(day):
    if production_day() != day:
        raise NarrationDeferred('production_day_closed')


@contextmanager
def reserved_speech(day):
    token = _RESERVED_DAY.set(day)
    try:
        yield
    finally:
        _RESERVED_DAY.reset(token)


def assert_submission_day():
    day = _RESERVED_DAY.get()
    if day is not None:
        assert_same_day(day)


def _validate(blob):
    if (not isinstance(blob, dict) or set(blob) != {'version', 'days'}
            or type(blob['version']) is not int or blob['version'] != 1 or not isinstance(blob['days'], dict)):
        raise RuntimeError('Invalid narration budget counter')
    for day, units in blob['days'].items():
        if (not isinstance(day, str) or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}', day)
                or type(units) is not int or not 0 <= units <= 999999):
            raise RuntimeError('Invalid narration budget counter')
    return blob['days']


def reserve_hosted(http, headers, account, model, parts):
    """Reserve full episode before speech. Return its actual KST debit day.

    GitHub Contents PUT uses the GET blob SHA and explicit main branch. Re-read
    only a definite 409; any timeout/unknown outcome stops without paid speech.
    The public counter contains *only* KST dates and aggregate units.
    """
    cap = configured_cap()
    if cap is None:
        return None
    units = budget_units(model, parts)
    balance = included_balance(account)
    if units > cap:
        raise NarrationDeferred('daily_cap')
    if units > balance:
        raise NarrationDeferred('included_balance')
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise RuntimeError('Narration budget repository identity unavailable')
    url = 'https://api.github.com/repos/' + repo + '/contents/' + COUNTER_PATH
    day = _RESERVED_DAY.get() or production_day()
    oldest = (dt.date.fromisoformat(day) - dt.timedelta(days=14)).isoformat()
    for attempt in range(3):
        assert_same_day(day)
        get = http(url + '?ref=main', headers=headers)
        sha = get.get('sha')
        if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{40}', sha):
            raise RuntimeError('Narration budget counter SHA unavailable')
        try:
            content = get['content']
            if not isinstance(content, str):
                raise TypeError
            blob = json.loads(base64.b64decode(''.join(content.split()), validate=True))
        except (KeyError, TypeError, ValueError, binascii.Error):
            raise RuntimeError('Narration budget counter unreadable') from None
        days = _validate(blob)
        accrued = days.get(day, 0)
        if accrued + units > cap:
            raise NarrationDeferred('daily_cap')
        # The subscription read is not atomic with other charges. Subtract all
        # today's reservations as an upper bound on in-flight debits, even
        # though already charged work may consequently be counted twice.
        if accrued + units > balance:
            raise NarrationDeferred('included_balance')
        days = {k: v for k, v in days.items() if k >= oldest}
        days[day] = accrued + units
        data = {'message': 'Reserve Shorts narration budget [skip ci]', 'branch': 'main', 'sha': sha,
                'content': base64.b64encode(json.dumps({'version': 1, 'days': days}, indent=2,
                                                       sort_keys=True).encode()).decode()}
        assert_same_day(day)
        try:
            result = http(url, data, headers, 'PUT')
        except RuntimeError as exc:
            if attempt < 2 and re.match(r'^api\.github\.com HTTP 409(?:\s|$)', str(exc)):
                continue
            if attempt < 2 and re.match(r'^HTTP 409 https://api\.github\.com/', str(exc)):
                continue
            raise RuntimeError('Narration budget reservation not verified; no speech attempted') from None
        saved = result.get('content') if isinstance(result, dict) else None
        if not isinstance(saved, dict) or not re.fullmatch(r'[0-9a-f]{40}', str(saved.get('sha', ''))):
            raise RuntimeError('Narration budget reservation not verified; no speech attempted')
        assert_same_day(day)
        return day
    raise AssertionError('Unreachable')
