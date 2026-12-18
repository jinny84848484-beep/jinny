"""Owner (CEO) recipe directive for World Kitchen (CEO order 2026-12-11).

A file directives/kitchen/<release YYYY-MM-DD>.json names a pre-checked recipe
to try FIRST. It only changes which dish is planned first; every source,
amount, timing, safety and review rule still applies. If the named recipe
fails a check, the normal replacement flow continues. A malformed directive is
ignored (logged), never a reason to hold the day.

Example:
{
  "day": "2026-12-12",
  "dish": "감바스 알 아히요 (langostinos al ajillo)",
  "country": "Spain",
  "appliance": "stovetop",
  "sources": ["https://...primary", "https://...confirming"],
  "stovetop_source": "https://...primary",
  "notes": ["2인분 기준, 출처 분량 그대로", "단계별 숫자 시간 없음: 색 변화 큐 사용"]
}
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')
APPLIANCES = {'microwave', 'rice_cooker', 'stovetop'}
FALLBACK_REASONS = ('source_unavailable', 'origin_unverified', 'quantity_unverified', 'method_unverified')
MAX_BYTES = 8000


def path_for(day):
    if not DAY.match(str(day)):
        raise ValueError('Kitchen directive day must be YYYY-MM-DD')
    return ROOT / 'directives' / 'kitchen' / (day + '.json')


def _text(value, limit, field):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('Kitchen directive ' + field + ' must be short non-empty text')
    if any(ord(c) < 32 for c in value):
        raise ValueError('Kitchen directive ' + field + ' has control characters')
    return ' '.join(value.split())


def validate(data, day):
    if not isinstance(data, dict) or data.get('day') != day:
        raise ValueError('Kitchen directive day does not match the release day')
    sources = data.get('sources')
    if (not isinstance(sources, list) or not 2 <= len(sources) <= 4
            or not all(isinstance(u, str) and u.startswith('https://') and ' ' not in u for u in sources)):
        raise ValueError('Kitchen directive needs 2-4 https sources')
    appliance = data.get('appliance')
    if appliance not in APPLIANCES:
        raise ValueError('Kitchen directive appliance must be microwave, rice_cooker or stovetop')
    clean = {'day': day, 'dish': _text(data.get('dish'), 120, 'dish'),
             'country': _text(data.get('country'), 60, 'country'),
             'appliance': appliance, 'sources': list(sources)}
    if appliance == 'stovetop':
        if data.get('stovetop_source') not in sources:
            raise ValueError('Kitchen directive stovetop_source must be one of its sources')
        clean['stovetop_source'] = data['stovetop_source']
    notes = data.get('notes', [])
    if not isinstance(notes, list) or len(notes) > 6:
        raise ValueError('Kitchen directive notes must be a short list')
    clean['notes'] = [_text(n, 200, 'note') for n in notes]
    return clean


def load(day):
    """Return the validated directive for the release day, or None."""
    try:
        path = path_for(day)
        if not path.is_file() or path.is_symlink():
            return None
        raw = path.read_bytes()
        if len(raw) > MAX_BYTES:
            raise ValueError('Kitchen directive file is too large')
        return validate(json.loads(raw.decode('utf-8')), day)
    except (ValueError, UnicodeDecodeError) as exc:
        print('Kitchen directive ignored: ' + str(exc)[:160], file=sys.stderr, flush=True)
        return None


def plan_clause(directive, recent=()):
    if not directive:
        return ''
    if directive['dish'] in recent:
        return ''  # Already tried or rejected: let the normal flow choose.
    return ('\nOWNER DIRECTIVE (issued the previous day; try it FIRST): plan this dish from these exact pages '
            'if they pass every source test in your rules. Open them; do not assume their content. For '
            'this dish, copy the directive dish into the dish field verbatim, use its appliance and cite '
            'at least two of its listed source pages. Write the viewer-facing title naturally. If these '
            'pages are unavailable or do not verify the origin, quantities or method, return a fully '
            'eligible different dish with one extra top-level field owner_directive_failure. Its value '
            'must be an object containing reason (one of ' + ', '.join(FALLBACK_REASONS) + ') and source '
            '(the exact listed URL relevant to that result). Return no extra field for a matching plan.'
            '\nDIRECTIVE: ' + json.dumps(directive, ensure_ascii=False))


def matches_sources(plan, directive):
    sources = plan.get('sources')
    if not isinstance(sources, list) or any(not isinstance(url, str) for url in sources):
        return False
    selected = set(sources)
    return (len(selected) >= 2 and selected.issubset(directive['sources'])
            and plan.get('appliance') == directive['appliance']
            and (directive['appliance'] != 'stovetop'
                 or plan.get('stovetop_source') == directive['stovetop_source']))


def pop_reported_fallback(plan, directive):
    report = plan.pop('owner_directive_failure', None)
    if not isinstance(report, dict):
        return None
    reason, source = report.get('reason'), report.get('source')
    if reason in FALLBACK_REASONS and source in directive['sources']:
        return reason
    return None
