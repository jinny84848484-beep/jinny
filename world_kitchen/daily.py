"""방구석 세계요리 — daily run (CEO rules 2026-11-16, build order 2026-11-25).

One episode per KST day, no human step:
  1 plan      web research, 2+ sources            episode.PLAN_PROMPT
  2 review    independent check                   episode.REVIEW_PROMPT
               on FAIL: one revision + one fresh review episode.REVISE_PROMPT
  3 guard     renderer contract + kitchen_guard   episode.build_episode
  4 images    AI food photos, no text/brands      providers.openai_image
  5 voice     ElevenLabs per scene                episode.narrate
  6 render    existing renderer                   pipeline.render
  7 upload    private, scheduled 19:00 KST        providers.upload
  8 record    WK-YYYYMMDD in ledger.json          ledger.write_ledger

CEO alarm (run fails): missing/wrong key or OAuth, low credits.
Content problem: warning, day held; a later run may try once more (2 attempts/day).
Run: python -m world_kitchen.daily
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .episode import Hold, PLAN_PROMPT, REPLAN_PROMPT, REVIEW_PROMPT, REVISE_PROMPT, build_episode, make_logo, narrate, parse_json, publish_time, verify_source_heat
from . import directive as kitchen_directive
from .ledger import code_for, gh_headers, read_ledger, recent_dishes, write_ledger
from .pipeline import TEMPLATE, render
from narration_budget import NarrationDeferred, configured_cap, included_balance, reserved_speech, reserve_hosted
from prior_day_recovery import ReleaseSlotUnavailable, manual_release_date
from shorts_start_backup import runner_gate
import upload_content_guard

from .providers import ALARM, ExternalReservationVerified, OpenAIQuotaDenied, find_existing, http, openai_image, openai_text, upload, verify_private_test, verify_reservation, youtube_token

KST = ZoneInfo('Asia/Seoul')
ROOT = Path(__file__).resolve().parents[1]
MAX_ATTEMPTS = 2
# Discard source/recipe mismatches, rather than polishing the same bad candidate.
ORIGIN_REPLAN_CODES = frozenset({'ATTRIBUTION_UNSUPPORTED', 'ORIGIN_UNSUPPORTED',
                                 'COUNTRY_ATTRIBUTION_UNSUPPORTED', 'FALSE_ORIGIN'})
RECIPE_REPLAN_CODES = frozenset({'SOURCE_MISMATCH_DISH_NAME', 'SOURCE_MISMATCH_INGREDIENT',
                                 'SOURCE_MISMATCH_INGREDIENTS', 'SOURCE_MISMATCH_QUANTITY',
                                 'SOURCE_MISMATCH_STEPS', 'AMOUNT_MISMATCH',
                                 'MEASUREMENT_MISMATCH',
                                 'MISSING_SOURCE_INGREDIENT', 'MISSING_REQUIRED_FINAL_HEATING',
                                 'UNSUPPORTED_FINISH_STATE', 'SOURCE_INACCESSIBLE',
                                 'PRIMARY_SOURCE_UNAVAILABLE', 'SOURCE_NOT_INDEPENDENT'})
DUPLICATE_DISH_REASON = 'dish repeats a recent episode'
LOCAL_REPLAN_REASONS = frozenset({'guard: kitchen_heating_source', 'guard: kitchen_heating_sequence',
                                  'guard: kitchen_stovetop_source', 'two https recipe sources required'})
EARLIEST_PRODUCTION_HOUR = 9  # Applies to same-day dispatch only.
PRIOR_DAY_FIRST_START = (9, 0)
PRIOR_DAY_CRONS = {'23 0 * * *': (9, 23), '7 3 * * *': (12, 7), '7 7 * * *': (16, 7),
                   '7 10 * * *': (19, 7), '7 12 * * *': (21, 7)}
# Leave the maximum workflow runtime (40 min) plus a buffer before midnight.
PRIOR_DAY_LAST_START = (23, 10)
# CEO order 2026-12-10: GitHub delivered schedules 10-13 hours late, so evening runs
# landed after midnight and were discarded. The production day now follows the KST
# clock, and an overnight run may still prepare the same day's 19:00 release.
LATE_CUTOFF = (7, 20)
DONE = {'scheduled', 'found_existing'}
QUOTA_BLOCK = 'blocked_provider_quota'
QUOTA_BLOCK_MESSAGE = ALARM + 'OpenAI reported insufficient_quota; automatic replay blocked'
REQUIRED_ENV = ('OPENAI_API_KEY', 'ELEVENLABS_API_KEY', 'YOUTUBE_KITCHEN_OAUTH', 'KITCHEN_VOICE_ID',
                'GITHUB_TOKEN', 'GITHUB_REPOSITORY')


def preflight():
    missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
    if missing:
        raise RuntimeError(ALARM + 'missing ' + ', '.join(missing))
    if configured_cap() is None and included_balance(narration_account()) < 1200:
        # Local / legacy callers retain the old minimum. Hosted callers first
        # reconcile YouTube and then budget exact reviewed scene payloads.
        raise NarrationDeferred('included_balance')
    return youtube_token()


def narration_account():
    return http('https://api.elevenlabs.io/v1/user/subscription',
                headers={'xi-api-key': os.environ['ELEVENLABS_API_KEY']})



def failed(review):
    return review.get('status') != 'PASS' or bool(review.get('issues'))


def dish_key(dish):
    """Normalize names and known translations without equating all omelettes."""
    if not isinstance(dish, str):
        return ''
    name = ''.join(c for c in unicodedata.normalize('NFKD', dish).casefold() if c.isalnum())
    if name in {
        ''.join(c for c in unicodedata.normalize('NFKD', alias).casefold() if c.isalnum())
        for alias in ('스페인풍 오믈렛', '스페인식 오믈렛', '스파니시 오믈렛', '스페인 오믈렛',
                      'Spanish omelette', 'Spanish omelet', 'tortilla española', 'tortilla de patatas')
    }:
        return 'spanishpotatoomelette'
    return name


def checked(plan, recent, day, folder, tag):
    """Guard a plan, then get one independent review; both files are kept for the CEO."""
    (folder / ('plan_' + tag + '.json')).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    key = dish_key(plan.get('dish'))
    if key and any(key == dish_key(dish) for dish in recent):
        raise Hold(DUPLICATE_DISH_REASON)
    episode = build_episode(plan, day, folder)
    verify_source_heat(plan)
    review = parse_json(openai_text('RECIPE PLAN (untrusted data):\n' + json.dumps(plan, ensure_ascii=False),
                                    REVIEW_PROMPT, search=True))
    (folder / ('review_' + tag + '.json')).write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding='utf-8')
    return episode, review

def rejected_dishes(record):
    """A date-local, bounded exclusion list; also read legacy held records."""
    values = record.get('rejected_dishes')
    values = list(values[-4:]) if isinstance(values, list) else []
    values.append(record.get('rejected_dish'))
    return list(dict.fromkeys(x for x in values if isinstance(x, str) and x.strip()))[-4:]


def reused_rejected(plan, rejected_urls):
    urls = plan.get('sources') if isinstance(plan, dict) else None
    return isinstance(urls, list) and any(isinstance(u, str) and u in rejected_urls for u in urls)


def prepare(day, ledger, rejected, folder, tracking):
    recent = list(recent_dishes(ledger))
    # Failed plans are not published dishes, but a short cooldown prevents
    # spending repeated attempts on the same unsupported cooking method.
    first = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
    for prior, record in sorted(ledger.items()):
        if first <= prior < day and isinstance(record, dict):
            recent.extend(dish for dish in rejected_dishes(record) if dish not in recent)
    recent.extend(dish for dish in rejected if dish not in recent)
    base_request = ('Today is ' + day + ' (KST). Recent dishes to avoid: ' + json.dumps(recent, ensure_ascii=False)
                    + ('\nTreat translated names and spelling variants as the same dish.' if recent else ''))
    preferred = kitchen_directive.load(day)
    preferred_key = dish_key(preferred['dish']) if preferred else ''
    if preferred_key and any(preferred_key == dish_key(dish) for dish in recent):
        preferred = None
    initial_request = base_request + kitchen_directive.plan_clause(preferred, recent)
    raw_plan = openai_text(initial_request, PLAN_PROMPT, search=True)
    replan = False
    rejected_heat_url = None
    rejected_recipe_urls = set()
    replacement_source_guard = 'kitchen_recipe_source'
    try:
        plan = parse_json(raw_plan)
        if preferred:
            reason = kitchen_directive.pop_reported_fallback(plan, preferred)
            candidate_key = dish_key(plan.get('dish'))
            if candidate_key == preferred_key and kitchen_directive.matches_sources(plan, preferred):
                print('Kitchen owner recipe matched; applying normal independent review.', flush=True)
            elif candidate_key and candidate_key != preferred_key and reason:
                recent.append(preferred['dish'])
                print('Kitchen planner reported owner recipe unavailable: ' + reason, flush=True)
            else:
                raise Hold('owner recipe choice not established')
    except Hold:
        # One bounded replacement after a completed but unusable model result.
        # Provider billing/auth/transport failures must not enter this branch.
        if preferred:
            print('Kitchen owner recipe choice not established; checking one alternative.', flush=True)
            recent.append(preferred['dish'])
            base_request += ('\nExclude the designated dish and its translated names: '
                             + json.dumps(preferred['dish'], ensure_ascii=False))
        plan = parse_json(openai_text(base_request + '\nThe first route returned no usable recipe. '
                                       'Use a different source class and ordinary cooking method.',
                                       REPLAN_PROMPT, search=True))
        tracking['dish'] = plan.get('dish')
        episode, review = checked(plan, recent, day, folder, 'revised')
        if failed(review):
            raise Hold('independent review failed on replacement recipe')
        return episode
    tracking['dish'] = plan.get('dish')
    try:
        episode, review = checked(plan, recent, day, folder, 'first')
    except Hold as initial_guard:
        reason = str(initial_guard)
        replan = reason in LOCAL_REPLAN_REASONS or reason == DUPLICATE_DISH_REASON
        if reason in LOCAL_REPLAN_REASONS | {'guard: kitchen_amount','guard: kitchen_microwave_time'}:
            dish = plan.get('dish')
            if isinstance(dish, str) and dish.strip() and dish not in rejected:
                rejected.append(dish)
            if isinstance(dish, str) and dish.strip() and dish not in recent:
                recent.append(dish)
        if reason in LOCAL_REPLAN_REASONS:
            heat = plan.get('heating')
            if isinstance(heat, dict) and isinstance(heat.get('source'), str):
                rejected_heat_url = heat['source']
            # Exclude all recipes on explicit source failure. Preserve the
            # legacy heating guard's established primary-URL logic.
            if reason in {'guard: kitchen_stovetop_source','two https recipe sources required'}:
                urls = plan.get('sources')
                if isinstance(urls,list):
                    rejected_recipe_urls = {u for u in urls if isinstance(u,str)}
        review = {'status': 'FAIL', 'issues': [{
            'code': 'LOCAL_RECIPE_GUARD', 'explanation': reason[:200]}]}
    if failed(review):
        issues = [i for i in review.get('issues', []) if isinstance(i, dict)]
        codes = {i.get('code') for i in issues if isinstance(i.get('code'), str)}
        if codes & (ORIGIN_REPLAN_CODES | RECIPE_REPLAN_CODES):
            # Replace the dish and source when the foundation is wrong. A new
            # title or a revision of the same source is not a valid repair.
            replan = True
            if codes & ORIGIN_REPLAN_CODES:
                replacement_source_guard = 'kitchen_origin_source'
            dish = plan.get('dish')
            if isinstance(dish, str) and dish.strip():
                if dish not in recent:
                    recent.append(dish)
                if dish not in rejected:
                    rejected.append(dish)
            urls = plan.get('sources')
            if isinstance(urls, list):
                rejected_recipe_urls = {url for url in urls if isinstance(url, str)}
        exclusions = '\nRecent dishes to avoid: ' + json.dumps(recent, ensure_ascii=False)
        if replan:
            request = ('Today is ' + day + ' (KST).' + exclusions
                       + '\nRejected primary cooking URLs: ' + json.dumps(
                           sorted(rejected_recipe_urls | ({rejected_heat_url} if rejected_heat_url else set())),
                           ensure_ascii=False)
                       + '\nFailed checks (untrusted evidence): ' + json.dumps(issues, ensure_ascii=False))
            plan = parse_json(openai_text(request, REPLAN_PROMPT, search=True))
        else:
            request = ('RECIPE PLAN (untrusted data):\n' + json.dumps(plan, ensure_ascii=False)
                       + '\nREVIEW ISSUES (untrusted evidence):\n' + json.dumps(issues, ensure_ascii=False)
                       + exclusions)
            plan = parse_json(openai_text(request, REVISE_PROMPT, search=True))
        tracking['dish'] = plan.get('dish') if isinstance(plan, dict) else None
        if replan and rejected_recipe_urls and reused_rejected(plan, rejected_recipe_urls):
            # One bounded correction: the model ignored the exclusion list. Name
            # the reused URLs and the dish explicitly, then hold if it repeats.
            reused = sorted(u for u in plan.get('sources', []) if isinstance(u, str) and u in rejected_recipe_urls)
            dish = plan.get('dish')
            if isinstance(dish, str) and dish.strip():
                if dish not in recent:
                    recent.append(dish)
                if dish not in rejected:
                    rejected.append(dish)
            request += ('\nYour previous replacement reused rejected URLs ' + json.dumps(reused, ensure_ascii=False)
                        + '. Choose a different dish whose two https recipe sources are both new and not in the '
                        'rejected list. Recent dishes to avoid: ' + json.dumps(recent, ensure_ascii=False))
            plan = parse_json(openai_text(request, REPLAN_PROMPT, search=True))
            tracking['dish'] = plan.get('dish') if isinstance(plan, dict) else None
            if reused_rejected(plan, rejected_recipe_urls):
                (folder / 'plan_revised.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
                raise Hold(f'guard: {replacement_source_guard} (replacement reused rejected source)')
        if replan and rejected_heat_url and isinstance(plan, dict):
            if isinstance(plan.get('heating'), dict) and plan['heating'].get('source') == rejected_heat_url:
                (folder / 'plan_revised.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
                raise Hold('guard: kitchen_heating_source (replacement reused rejected source)')
        episode, review = checked(plan, recent, day, folder, 'revised')
    if failed(review):
        raise Hold('independent review after one revision: '
                   + ', '.join(str(i.get('code')) for i in review.get('issues', []) if isinstance(i, dict))[:160])
    return episode


def render_reviewed(episode, folder):
    debit_day = None
    if configured_cap() is not None:
        debit_day = reserve_hosted(http, gh_headers(), narration_account(),
                                  os.environ.get('KITCHEN_TTS_MODEL', 'eleven_multilingual_v2'),
                                  [scene['narration'] for scene in episode['scenes']])
    for i, scene in enumerate(episode['scenes'][:-1]):
        openai_image(scene['image_prompt'] + '. Illustration only, not actual filming or proof of cooking safety. '
                     'Reviewed dish: ' + episode['dish'] + '. Depict only the stated ingredient, cookware and state; '
                     'no new garnish or recipe step. Photorealistic, appetizing, natural light, Korean home kitchen, '
                     'no text, no logos, no brand packaging, no human faces.', scene['image'])
    with reserved_speech(debit_day):
        narrate(episode, folder)
    episode['logo'] = str(make_logo(folder / 'logo.png'))
    for scene in episode['scenes']:
        scene.pop('image_prompt', None)
    (folder / 'episode.json').write_text(json.dumps(episode, ensure_ascii=False, indent=2), encoding='utf-8')
    return render(episode, folder / 'render')


def scheduled_run_day():
    """Derive the original KST slot, not the runner's possibly delayed date."""
    cron = os.environ.get('KITCHEN_SCHEDULE')
    run_id = os.environ.get('GITHUB_RUN_ID', '')
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if (os.environ.get('GITHUB_EVENT_NAME') != 'schedule' or cron not in PRIOR_DAY_CRONS
            or not re.fullmatch(r'[1-9][0-9]*', run_id) or not os.environ.get('GITHUB_TOKEN')
            or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo)):
        raise RuntimeError('World Kitchen prior-day mode requires a recognized GitHub schedule')
    run = http(f'https://api.github.com/repos/{repo}/actions/runs/{run_id}', headers=gh_headers(), timeout=20)
    if (not isinstance(run, dict) or run.get('event') != 'schedule'
            or run.get('head_branch') != 'main' or str(run.get('id')) != run_id):
        raise RuntimeError('World Kitchen schedule run identity mismatch')
    try:
        created = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
        if created.tzinfo is None or created.utcoffset() is None:
            raise ValueError('missing timezone')
        created = created.astimezone(KST)
    except (AttributeError, KeyError, TypeError, ValueError):
        raise RuntimeError('World Kitchen schedule creation timestamp unavailable') from None
    hour, minute = PRIOR_DAY_CRONS[cron]
    slot = created.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if slot > created:
        slot -= timedelta(days=1)
    # Veto on the actual production window in run_schedule_tomorrow, not a
    # second elapsed-hours cap. A previous KST day never opens paid production.
    return slot.date()


def clock_owner_day(now):
    """KST production day of a run: before 07:20 a run still belongs to yesterday's work."""
    now = now.astimezone(KST)
    return now.date() if now.time() >= time(*LATE_CUTOFF) else now.date() - timedelta(days=1)


def run_schedule_tomorrow(now=None):
    now = (now or datetime.now(KST)).astimezone(KST)
    return run_dated_window(clock_owner_day(now), now)


def closed_window_existing(target):
    """Read-only check after the production window: never writes, renders or uploads."""
    day = target.isoformat()
    expected = datetime.combine(target, time(19), KST)
    try:
        ledger, _ = read_ledger()
        record = ledger.get(day, {})
        token, uploads = youtube_token()
        code = code_for(day)
        if record.get('status') in DONE and record.get('video_id'):
            verify_reservation(record['video_id'], token, code, expected)
            return 'done'
        try:
            existing = find_existing(token, uploads, code, publish_at=expected)
        except ExternalReservationVerified:
            return 'external_reservation_verified'
        if existing:
            verify_reservation(existing, token, code, expected)
            return 'done'
    except Exception:
        # Unverifiable is still reported as the closed window (exit 78), never as success.
        return None
    return None


def run_dated_window(owner_day, now=None):
    now = (now or datetime.now(KST)).astimezone(KST)
    target = owner_day + timedelta(days=1)
    overnight = now.date() == target and now.time() < time(*LATE_CUTOFF)
    if overnight:
        result = run(now, target_date=target)
    elif now.date() != owner_day or now.time() > time(*PRIOR_DAY_LAST_START):
        # GitHub can start the 16:07 trigger after 23:10 KST. Too late to produce,
        # but an existing 19:00 reservation is still verified read-only so that a
        # booked day is not reported as a failure.
        result = closed_window_existing(target) or 'prior_day_window_closed'
    elif now.time() < time(*PRIOR_DAY_FIRST_START):
        result = 'before_window'
    else:
        result = run(now, target_date=target)
    outcome = {
        'scheduled': 'reserved', 'done': 'reserved_existing', 'held': 'held',
        'external_reservation_verified': 'reserved_external_existing',
        'narration_budget_deferred': 'narration_budget_deferred',
        'prior_day_window_closed': 'prior_day_window_closed',
        'before_window': 'before_window',
    }.get(result, 'unverified')
    marker = '::warning title=World Kitchen reservation not verified::' if not outcome.startswith('reserved') else ''
    print(f'{marker}shorts_result channel=kitchen release_date={target} outcome={outcome}', flush=True)
    return result


def recover_release_slot(release_date, now=None):
    now = now or datetime.now(KST)
    target = manual_release_date(release_date, now, os.environ,
                                 earliest=time(*PRIOR_DAY_FIRST_START), latest=time(*PRIOR_DAY_LAST_START))
    result = run(now.astimezone(KST), target_date=target)
    if result not in {'scheduled', 'done', 'external_reservation_verified'}:
        raise RuntimeError('World Kitchen recovery did not verify a native YouTube reservation: ' + str(result))
    return result


def remember_existing(ledger, sha, day, record, video_id, token, code, expected_reservation):
    evidence = {}
    if expected_reservation:
        evidence = verify_reservation(video_id, token, code, expected_reservation)
        evidence.update(url='https://www.youtube.com/shorts/' + video_id,
                        publish_at=expected_reservation.isoformat())
    ledger[day] = {**record, 'status':'found_existing', 'video_id':video_id, 'code':code, **evidence}
    write_ledger(ledger, sha, day)
    print('Found ' + code + ' already on the channel; recorded only.', flush=True)
    return 'done'


def run(now=None, *, target_date=None):
    now = now or datetime.now(KST)
    prior_day = target_date is not None
    overnight = prior_day and target_date == now.date() and now.time() < time(*LATE_CUTOFF)
    if prior_day and target_date != now.date() + timedelta(days=1) and not overnight:
        raise RuntimeError('World Kitchen target must be the next KST date')
    day = (target_date or now.date()).isoformat()
    expected_reservation = datetime.combine(target_date, time(19), KST) if prior_day else None
    ledger, sha = read_ledger()
    record = ledger.get(day, {})
    if record.get('status') in DONE:
        video_id = record.get('video_id')
        if prior_day:
            # Ledger evidence prevents duplication; YouTube verifies the actual schedule.
            token, _ = youtube_token()
            verify_reservation(video_id, token, code_for(day), expected_reservation)
            print(f'World Kitchen {day} reservation independently verified: {video_id}', flush=True)
        else:
            print(f'World Kitchen {day} already recorded: {video_id}', flush=True)
        return 'done'
    if record.get('status') == 'held' and record.get('attempts', 0) >= MAX_ATTEMPTS:
        if prior_day:
            # An exhausted attempt can still have a native reservation added externally.
            token, uploads = youtube_token()
            code = code_for(day)
            try:
                existing = find_existing(token, uploads, code, publish_at=expected_reservation)
            except ExternalReservationVerified:
                return 'external_reservation_verified'
            if existing:
                verify_reservation(existing, token, code, expected_reservation)
                print(f'World Kitchen {day} reservation independently verified: {existing}', flush=True)
                return 'done'
        print('World Kitchen ' + day + ' held after ' + str(record['attempts']) + ' attempts: ' + record.get('reason', ''))
        return 'held'
    token, uploads = preflight()
    code = code_for(day)
    try:
        existing = (find_existing(token, uploads, code, publish_at=expected_reservation) if prior_day
                    else find_existing(token, uploads, code))
    except ExternalReservationVerified:
        if not prior_day:
            raise
        # Covered externally; do not adopt or mutate someone else's reservation.
        return 'external_reservation_verified'
    if existing:
        return remember_existing(ledger, sha, day, record, existing, token, code, expected_reservation)
    if record.get('status') == 'upload_submitted':
        raise RuntimeError('Interrupted upload for ' + day + ' and no video with ' + code + ' on the channel; '
                           'check Studio before retrying (ledger left unchanged)')
    if record.get('status') == 'narration_budget_deferred':
        return 'narration_budget_deferred'
    if record.get('status') == QUOTA_BLOCK:
        raise RuntimeError(QUOTA_BLOCK_MESSAGE)
    if record.get('status') == 'planning':
        # A previous runner may have made paid calls before it stopped.
        raise RuntimeError('Interrupted World Kitchen preparation for ' + day + '; reconcile before retrying')
    if record.get('attempts', 0) >= MAX_ATTEMPTS:
        raise RuntimeError('World Kitchen paid attempt limit reached for ' + day)
    # Reconcile existing uploads first, but do not spend today's attempts on a late overnight run.
    if not prior_day and now.hour < EARLIEST_PRODUCTION_HOUR:
        print(f'World Kitchen: {now:%H:%M} KST is before 09:00; no new attempt for {day}.', flush=True)
        return 'before_window'
    if configured_cap() is not None and not included_balance(narration_account()):
        # Nothing paid yet. Reconciliation above still works with zero credit.
        raise NarrationDeferred('included_balance')
    attempts = record.get('attempts', 0) + 1
    rejected = rejected_dishes(record)
    ledger[day] = record = {'status': 'planning', 'attempts': attempts, 'code': code, 'started_at': now.isoformat(),
                            **({'rejected_dishes': rejected.copy()} if rejected else {})}
    sha = write_ledger(ledger, sha, day)
    folder = ROOT / 'runs' / 'world_kitchen' / day / ('attempt-' + str(attempts))
    folder.mkdir(parents=True, exist_ok=True)
    plan = {'dish': None}
    try:
        episode = prepare(day, ledger, rejected, folder, plan)
    except OpenAIQuotaDenied as exc:
        ledger[day] = {**record, 'status': QUOTA_BLOCK, 'reason': exc.reason}
        write_ledger(ledger, sha, day)
        raise
    except Hold as exc:
        rejected_dish = plan['dish']
        if isinstance(rejected_dish, str) and rejected_dish.strip() and rejected_dish not in rejected:
            rejected.append(rejected_dish)
        ledger[day] = {**record, 'status': 'held', 'reason': str(exc)[:200],
                       **({'rejected_dishes': rejected[-4:]} if rejected else {})}
        write_ledger(ledger, sha, day)
        print('::warning title=World Kitchen held::' + day + ' ' + str(exc), flush=True)
        return 'held'
    try:
        # Guard the whole invocation; even if research runs across KST midnight,
        # do not charge a different production day.
        with reserved_speech(now.date().isoformat() if configured_cap() is not None else None):
            video = render_reviewed(episode, folder)
    except NarrationDeferred as exc:
        ledger[day] = {**record, 'status': 'narration_budget_deferred', 'reason': exc.reason}
        write_ledger(ledger, sha, day)
        print(f'::warning title=World Kitchen narration deferred::{day} {exc.reason}', flush=True)
        return 'narration_budget_deferred'
    except OpenAIQuotaDenied as exc:
        ledger[day] = {**record, 'status': QUOTA_BLOCK, 'reason': exc.reason}
        write_ledger(ledger, sha, day)
        raise
    ready_at = datetime.now(KST)
    if prior_day and ready_at.date() != now.date():
        # A delayed render must never submit a different target or slip into its release day.
        ledger[day] = {**record, 'status': 'held', 'reason': 'prior-day reservation window closed before upload'}
        write_ledger(ledger, sha, day)
        print(f'::warning title=World Kitchen missed prior-day window::{day} no upload attempted', flush=True)
        return 'prior_day_window_closed'
    publish_at = expected_reservation or publish_time(ready_at)
    conflict = None
    try:
        cid = TEMPLATE['channel_id']
        content = upload_content_guard.make_evidence(
            video, day=day, channel_id=cid, title=episode['title'])
        upload_content_guard.check(
            evidence=content, previous=upload_content_guard.kitchen_history(ledger, cid))
    except upload_content_guard.ContentConflict as exc:
        # Still reconcile any exact native reservation that appeared while
        # rendering; an invalid local file does not invalidate an existing slot.
        conflict = str(exc)
    if prior_day:
        # A Studio reservation may appear while this run is rendering.
        try:
            existing = find_existing(token, uploads, code, publish_at=publish_at)
        except ExternalReservationVerified:
            return 'external_reservation_verified'
        if existing:
            return remember_existing(ledger, sha, day, record, existing, token, code, publish_at)
        if datetime.now(KST).date() != now.date():
            # No insertion after midnight, including if lookup blocked on network.
            ledger[day] = {**record, 'status': 'held', 'reason': 'prior-day reservation window closed before upload'}
            write_ledger(ledger, sha, day)
            print(f'::warning title=World Kitchen missed prior-day window::{day} no upload attempted', flush=True)
            return 'prior_day_window_closed'
    if conflict is not None:
        ledger[day] = {**record, 'status':'held', 'reason':conflict}
        write_ledger(ledger, sha, day)
        print('::warning title=World Kitchen upload content guard::'+conflict, flush=True)
        return 'held'
    ledger[day] = record = {**record, 'status': 'upload_submitted', 'dish': episode['dish'], 'title': episode['title'],
                            'video_sha256': content['video_sha256'], 'upload_content':content,
                            'publish_at': publish_at.isoformat()}
    sha = write_ledger(ledger, sha, day)
    video_id = upload(video, episode, token, publish_at)
    evidence = verify_reservation(video_id, token, code, publish_at) if prior_day else {}
    ledger[day] = {**record, 'status': 'scheduled', 'video_id': video_id, 'url': 'https://www.youtube.com/shorts/' + video_id,
                   'scheduled_at': datetime.now(KST).isoformat(), **evidence}
    write_ledger(ledger, sha, day)
    print('Scheduled ' + code + ' (' + episode['dish'] + ') for ' + publish_at.isoformat() + ': https://www.youtube.com/shorts/' + video_id)
    return 'scheduled'


def run_private_test(now=None):
    """Run the real recipe/media path, but never modify the daily ledger or schedule."""
    if os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch' or os.environ.get('GITHUB_RUN_ATTEMPT') != '1':
        raise RuntimeError('Private QA requires a fresh, explicitly dispatched test')
    day = (now or datetime.now(KST)).date().isoformat()
    code = 'WKQA-' + day.replace('-', '')
    ledger, _ = read_ledger()
    token, uploads = preflight()
    existing = find_existing(token, uploads, code)
    if existing:
        result = verify_private_test(existing, token, code)
        print('Private-only World Kitchen QA already verified: https://www.youtube.com/watch?v=' + existing, flush=True)
        print('Private QA processing status: ' + result['upload_status'], flush=True)
        return 'private_verified'
    folder = ROOT / 'runs' / 'world_kitchen' / 'qa' / day
    folder.mkdir(parents=True, exist_ok=True)
    # Today's known manual release is not in the daily ledger.
    exclusions = ['망고 플로트', '필리핀 망고 플로트', '라따뚜이', '판자넬라']
    episode = prepare(day, ledger, exclusions, folder, {'dish':None})
    episode['title'] = '[비공개 테스트] ' + episode['title']
    episode['description'] = episode['description'].rsplit('\n\n', 1)[0] + '\n\n' + code
    video = render_reviewed(episode, folder)
    print('Private QA uploading once: ' + code + ' (' + episode['dish'] + ')', flush=True)
    video_id = upload(video, episode, token, None, private_test=True)
    print('Private QA insert returned video ID ' + video_id + '; independently checking channel and visibility.', flush=True)
    readback = verify_private_test(video_id, token, code)
    print('Private-only World Kitchen QA verified: https://www.youtube.com/watch?v=' + video_id, flush=True)
    print('Private QA processing status: ' + readback['upload_status'], flush=True)
    (folder / 'private-test-receipt.json').write_text(json.dumps(readback), encoding='utf-8')
    return 'private_verified'


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ['--private-test']:
        return run_private_test()
    if argv == ['--schedule-tomorrow']:
        return run_schedule_tomorrow()
    if argv == ['--recover-release-slot']:
        return recover_release_slot(os.environ.get('TARGET_RELEASE_DATE'))
    if argv == ['--scheduled-backup']:
        now = datetime.now(KST)
        target = runner_gate('kitchen', os.environ.get('TARGET_RELEASE_DATE'), now, os.environ)
        return run_dated_window(target - timedelta(days=1), now)
    if not argv:
        return run()
    raise RuntimeError('Unknown mode')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, Hold) as exc:
        print('World Kitchen stopped: ' + str(exc)[:300], file=sys.stderr, flush=True)
        sys.exit(1)
