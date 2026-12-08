"""Run World Kitchen with an allowlisted public Actions log.

The child receives the original arguments and inherits provider configuration.
Its output, including third-party messages and tracebacks, is never forwarded
verbatim unless it matches a complete, fixed-shape operational status line.
"""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import date

from openai_billing_guard import BILLING_BLOCK_CODES

_RESULT = re.compile(
    r'(?:\:\:warning title=World Kitchen reservation not verified\:\:)?'
    r'shorts_result channel=kitchen release_date=(unknown|[0-9]{4}-[0-9]{2}-[0-9]{2}) '
    r'outcome=(reserved|reserved_existing|reserved_external_existing|held|narration_budget_deferred|prior_day_window_closed|'
    r'before_window|slot_unidentified|unverified)'
)
_OUTCOMES = frozenset({
    'manual_reservation_present', 'openai_insufficient_quota', 'openai_429_unclassified', 'youtube_oauth',
    'preflight_configuration', 'interrupted_upload', 'narration_budget_deferred',
    'upload_content_held', 'editorial_held', 'stopped_unclassified',
})
_DIAGNOSTICS = (
    ('World Kitchen stopped: Unmarked World Kitchen private reservation ', 'manual_reservation_present'),
    ('OpenAI reported insufficient_quota', 'openai_insufficient_quota'),
    ('YOUTUBE_KITCHEN_OAUTH', 'youtube_oauth'),
    ('YouTube OAuth refresh failed', 'youtube_oauth'),
    ('Interrupted upload for ', 'interrupted_upload'),
)
_WARNING = (
    ('::warning title=World Kitchen narration deferred::', 'narration_budget_deferred'),
    ('::warning title=World Kitchen upload content guard::', 'upload_content_held'),
    ('::warning title=World Kitchen held::', 'editorial_held'),
)


def public_line(line):
    """Return safe constants or validated KST date and symbolic outcome only."""
    line = line.rstrip('\r\n')
    m = _RESULT.fullmatch(line)
    if m:
        day, outcome = m.groups()
        if day != 'unknown':
            try:
                date.fromisoformat(day)
            except ValueError:
                return None
        elif outcome != 'slot_unidentified':
            return None
        return line
    for prefix, reason in _WARNING:
        if line.startswith(prefix):
            return _diagnostic(reason)
    if line.startswith('World Kitchen stopped: '):
        if line.startswith('World Kitchen stopped: CEO ALARM (World Kitchen connection/credits): api.openai.com HTTP 429 billing_reason='):
            code = line.rsplit('=', 1)[-1]
            if code in BILLING_BLOCK_CODES:
                return _diagnostic('openai_insufficient_quota')
        if line == 'World Kitchen stopped: api.openai.com HTTP 429':
            return _diagnostic('openai_429_unclassified')
        for token, reason in _DIAGNOSTICS:
            if token in line:
                return _diagnostic(reason)
        if 'CEO ALARM' in line and 'missing' in line:
            return _diagnostic('preflight_configuration')
        return _diagnostic('stopped_unclassified')
    return None


def _diagnostic(reason):
    assert reason in _OUTCOMES
    return f'world_kitchen_diagnostic reason={reason}'


def run(argv=()):
    emitted = set()
    with subprocess.Popen(
        [sys.executable, '-u', '-m', 'world_kitchen.daily', *argv],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding='utf-8', errors='replace',
    ) as child:
        assert child.stdout is not None
        for line in child.stdout:
            safe = public_line(line)
            if safe and safe not in emitted:
                print(safe, flush=True)
                emitted.add(safe)
        code = child.wait()
    if code and not any(x.startswith('world_kitchen_diagnostic ') for x in emitted):
        print(_diagnostic('stopped_unclassified'), flush=True)
    return code if code >= 0 else 128 - code


if __name__ == '__main__':
    sys.exit(run(sys.argv[1:]))
