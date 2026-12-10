"""Decision gate for an independent, single production-start backup for Shorts.

There is no automatic retry after an observed start/error or ambiguous dispatch.
The production runner independently verifies the native reservation inventory and ledger.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
import os

from prior_day_recovery import SEOUL, ReleaseSlotUnavailable, manual_release_date
from shorts_schedule_watch import ACTIVE, CHANNELS, instant

MODE = 'scheduled_backup'
REPO = 'jinny84848484-beep/jinny'
EARLIEST = time(10, 30)
LATEST = time(21, 40)
MAX_BYTES = 8_000_000


def backup_release_date(value, now, environment):
    if environment.get('GITHUB_RUN_ATTEMPT') != '1':
        raise ReleaseSlotUnavailable('Backup must be a fresh run, not a workflow retry')
    return manual_release_date(value, now, environment, earliest=EARLIEST, latest=LATEST)


GATE_RE = re.compile(r'Reservation gate: (ojirap|kitchen) \| KST release: ([0-9]{4}-[0-9]{2}-[0-9]{2}) '
                     r'\| (verified|not_verified) \| ([a-z_]+)')


def closed_for_earlier_day(messages, channel, target):
    """True only if a run's own gate notes say it closed for an earlier release day.

    A late native run for yesterday's slot stops with prior_day_window_closed
    before production. Any other, missing or mixed evidence keeps the veto.
    """
    gates = [GATE_RE.fullmatch(str(m).strip()) for m in messages if 'Reservation gate:' in str(m)]
    if not gates or any(g is None for g in gates):
        return False
    for g in gates:
        if g.group(1) != channel or g.group(3) != 'not_verified' or g.group(4) != 'prior_day_window_closed':
            return False
        try:
            if date.fromisoformat(g.group(2)) >= target:
                return False
        except ValueError:
            return False
    return True


def decision(snapshot, channel, now, target, *, workflow_run_id=None, closed_runs=frozenset()):
    """Return a fixed state. A listed run can veto, not prove a reservation.

    closed_runs: ids of completed native runs proven (by their gate notes) to
    have stopped for an earlier release day; only those stop vetoing.
    """
    if not isinstance(target, date) or isinstance(target, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Explicit release date and aware clock required')
    now = now.astimezone(SEOUL)
    if target != now.date() + timedelta(days=1) or not EARLIEST <= now.time() <= LATEST:
        return 'outside_prior_day_window'
    path = CHANNELS[channel][1]
    if not isinstance(snapshot, dict):
        raise ValueError('Invalid Actions snapshot')
    rows, total = snapshot.get('workflow_runs'), snapshot.get('total_count')
    if not isinstance(rows, list) or type(total) is not int or total != len(rows) or total >= 100:
        return 'incomplete_actions_snapshot'
    ids = set()
    candidates = []
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid workflow run')
        rid = row.get('id')
        if type(rid) is not int or rid <= 0 or rid in ids:
            raise ValueError('Invalid or duplicate workflow run')
        ids.add(rid)
        if row.get('head_branch') != 'main' or str(row.get('path', '')).split('@', 1)[0] != path:
            raise ValueError('Unexpected branch or workflow in Actions listing')
        born = instant(row.get('created_at'))
        if born < day_start or born > now + timedelta(seconds=5):
            raise ValueError('Actions listing outside exact KST date')
        if row.get('status') not in ACTIVE | {'completed'} or row.get('event') not in {'schedule', 'workflow_dispatch'}:
            raise ValueError('Unrecognized Actions run state or trigger')
        if rid == workflow_run_id:
            if row['event'] != 'workflow_dispatch' or row['status'] not in ACTIVE:
                raise ValueError('Backup run identity mismatch')
        elif not (row['event'] == 'schedule' and row['status'] == 'completed'
                  and (born.time() < CHANNELS[channel][2][0] or rid in closed_runs)):
            # A completed automatic run created before the first scheduled
            # slot cannot cover tomorrow. An active or manual run still vetoes.
            candidates.append(row)
    if workflow_run_id is not None and workflow_run_id not in ids:
        return 'own_backup_not_visible'
    # No replay of a possible target-day attempt even if it failed/cancelled.
    return 'another_run_exists' if candidates else 'dispatch_allowed'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def github_request(workflow, token, *, created_since=None, target=None):
    name = CHANNELS[workflow][1].rsplit('/', 1)[-1]
    base = f'https://api.github.com/repos/{REPO}/actions/workflows/{name}'
    if target is None:
        if created_since is None:
            raise ValueError('Missing date filter')
        url = base + '/runs?' + urlencode({'branch': 'main', 'per_page': 100, 'created': '>=' + created_since})
        data = None
    else:
        url = base + '/dispatches'
        data = json.dumps({'ref': 'main', 'inputs': {
            'mode': MODE, 'target_release_date': target.isoformat()}}).encode('utf-8')
    headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    if token:
        headers['Authorization'] = 'Bearer ' + token
    with build_opener(NoRedirect).open(Request(url, data=data, headers=headers), timeout=20) as res:
        if target is not None:
            return res.status in (200, 204)
        payload = res.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError('Actions snapshot too large')
        return json.loads(payload)


def api_get(path, token):
    headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    with build_opener(NoRedirect).open(Request(f'https://api.github.com/repos/{REPO}/' + path,
                                               headers=headers), timeout=20) as res:
        payload = res.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError('Actions response too large')
    return json.loads(payload)


def run_annotations(run_id, token):
    jobs = api_get(f'actions/runs/{int(run_id)}/jobs?per_page=20', token)
    out = []
    for job in jobs.get('jobs', []):
        notes = api_get(f'check-runs/{int(job["id"])}/annotations?per_page=50', token)
        out += [n.get('message', '') for n in notes if isinstance(n, dict)]
    return out


def find_closed_runs(snapshot, channel, target, token):
    """Ids of completed native runs that closed for an earlier day. Errors exclude nothing."""
    found = set()
    for row in (snapshot or {}).get('workflow_runs') or []:
        if not (isinstance(row, dict) and row.get('event') == 'schedule' and row.get('status') == 'completed'
                and type(row.get('id')) is int):
            continue
        try:
            if closed_for_earlier_day(run_annotations(row['id'], token), channel, target):
                found.add(row['id'])
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return frozenset(found)


def list_today(channel, token, now):
    since = now.astimezone(SEOUL).replace(hour=0, minute=0, second=0, microsecond=0)
    return github_request(channel, token, created_since=since.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'))


def runner_gate(channel, release_date, now, environment):
    """Fail closed if a native or manual run arrived before this producer took its lock."""
    target = backup_release_date(release_date, now, environment)
    rid, token = environment.get('GITHUB_RUN_ID', ''), environment.get('GITHUB_TOKEN', '')
    if (not re.fullmatch(r'[1-9][0-9]*', rid) or not token
            or environment.get('GITHUB_REPOSITORY') != REPO):
        raise ReleaseSlotUnavailable('Backup runner identity or read credential unavailable')
    try:
        snapshot = list_today(channel, token, now)
        status = decision(snapshot, channel, now, target, workflow_run_id=int(rid),
                          closed_runs=find_closed_runs(snapshot, channel, target, token))
    except (OSError, ValueError, TypeError):
        raise ReleaseSlotUnavailable('Backup could not verify Actions inventory') from None
    if status != 'dispatch_allowed':
        raise ReleaseSlotUnavailable('Backup skipped: ' + status)
    return target


def run_external(channel, target, state_dir, *, execute=False, now=None, token=None):
    """Call from a single independent scheduler; simulate by default.

    A durable local claim is written before POST. An unknown result must only
    be reconciled against Actions; do not remove claims and replay requests.
    """
    now = now or datetime.now(SEOUL)
    snapshot = list_today(channel, token, now)
    status = decision(snapshot, channel, now, target,
                      closed_runs=find_closed_runs(snapshot, channel, target, token))
    if status != 'dispatch_allowed' or not execute:
        return status
    if not token:
        raise ValueError('Actions write credential is not configured')
    if state_dir is None:
        raise ValueError('Durable backup claim directory required')
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = state_dir / f'{target.isoformat()}-{channel}.claim'
    try:
        with marker.open('x', encoding='utf-8') as claim:
            claim.write(now.isoformat() + '\n')
            claim.flush()
            os.fsync(claim.fileno())
    except FileExistsError:
        return 'already_claimed'
    # Re-read with a fresh clock immediately before POST. Keep claim on isolation,
    # any ambiguous transport result or changed state. No second POST.
    observed_at = datetime.now(SEOUL)
    again = list_today(channel, token, observed_at)
    status = decision(again, channel, observed_at, target,
                      closed_runs=find_closed_runs(again, channel, target, token))
    if status != 'dispatch_allowed':
        return status
    return 'dispatch_accepted' if github_request(channel, token, target=target) else 'dispatch_unverified'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--channel', required=True, choices=tuple(CHANNELS))
    p.add_argument('--release-date', required=True, help='Explicit next KST date (YYYY-MM-DD)')
    p.add_argument('--state-dir', type=Path)
    p.add_argument('--execute', action='store_true')
    args = p.parse_args(argv)
    try:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', args.release_date):
            raise ValueError('Invalid release date')
        target = date.fromisoformat(args.release_date)
        result = run_external(args.channel, target, args.state_dir, execute=args.execute,
                              token=os.getenv('SHORTS_ACTIONS_BACKUP_TOKEN'))
    except HTTPError as exc:
        print(f'backup_start channel={args.channel} outcome=actions_http_error status={exc.code}')
        return 2
    except (OSError, ValueError, TypeError, URLError):
        print(f'backup_start channel={args.channel} outcome=unverified')
        return 2
    print(f'backup_start channel={args.channel} release_date={target} outcome={result}')
    return 2 if result in {'incomplete_actions_snapshot', 'dispatch_unverified'} else 0


if __name__ == '__main__':
    raise SystemExit(main())
