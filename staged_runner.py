"""Fail-closed one-run staging. Imported only by explicit stage_produce mode.

No plaintext checkpoint, private-key file, credential export or automatic retry.
Public keys/ciphertext are public; reviewed publication-ready jobs follow the
existing journal behavior. All review/render/upload guards remain shared.
"""
import copy
from start_guard import assert_staged_start
import base64
import hashlib
import json
import os
import re
import time

import cloud_runner as c
from staged_transfer import MAX_BYTES, canonical, create_receiver

REPOSITORY = 'jinny84848484-beep/jinny'
START_STATES = {'draft_validation_failed', 'research_completed_unusable', 'editorial_review_failed'}

DEC1_MODE = 'stage_dec1_reserved_recovery'
DEC1_DAY = '2026-12-01'
DEC1_PRIOR_DAY = '2026-11-30'
DEC1_NAMESPACE = 'dec1_reserved_recovery'
DEC1_RECORD_HASH = '30ff8d87ae1438967f53b03ef8d28561b7dc40dc0583136075701f919358a91f'
DEC1_PAYLOAD_HASH = 'ef47a7ae7b8c7860d51e102e16cf588c5d58b22582d3e69be5260a7587c49867'
DEC1_PHOTOS = {
    'seoul-seasonal-diesel-grade-five-2026': (
        'File:View of Night Traffic from Above in Seoul-4.jpg',
        'File:Car exhaust pipe is visible on a vehicle in a junkyard.jpg',
    ),
    'winter-home-gas-cashback-2026': ('File:HouseholdGasMeter.jpg', 'File:Gasboiler.JPG'),
}
DEC1_TOPICS = frozenset(DEC1_PHOTOS)


def dec1_window(now, *, minimum_minutes=5):
    if (now.date().isoformat() not in {DEC1_PRIOR_DAY, DEC1_DAY}
            or c.morning_release(DEC1_DAY) <= now + c.dt.timedelta(minutes=minimum_minutes)):
        raise RuntimeError('Dec 1 reserve recovery window closed')
    return c.morning_release(DEC1_DAY)


def assert_dec1_no_conflicts(ledger, record):
    publish_at = c.morning_release(DEC1_DAY)
    if (record.get('scheduled_for') != c.youtube_time(publish_at)
            or record.get('scheduled_uploads')
            or any(row.get('channel') == 'ojirap' and (
                str(row.get('job_id', '')).startswith(DEC1_DAY + '-')
                or str(row.get('at', '')).startswith(DEC1_DAY))
                for row in ledger.get('publications', []))
            or any(row.get('production_date') == DEC1_DAY
                for row in ledger.get('additional_batches', {}).values())):
        raise RuntimeError('Dec 1 reservation identity or duplicate conflict')
    c.assert_no_unresolved_additional(ledger)


def assert_dec1_reviewed_pair(ledger, jobs):
    record = ledger['days'][DEC1_DAY]
    assert_dec1_no_conflicts(ledger, record)
    approved = record.get('jobs') or []
    if (record.get('status') != 'reviewed' or record.get('editorial_exclusions')
            or len(approved) != 2
            or {job.get('id') for job in approved} != {job['id'] for job in jobs}):
        raise RuntimeError('Dec 1 reserve requires both fresh stories to pass')
    decision = c.parse_editorial_review(record['review'], approved, record['media'])
    if decision['status'] != 'PASS':
        raise RuntimeError('Dec 1 reserve requires both fresh stories to pass')



STAGES = ('journal_start', 'await_envelope', 'decrypt_envelope', 'offline_validation', 'preflight',
          'review_marker', 'editorial_review', 'publish')
_FIXED_MESSAGE_SOURCES = ('cloud_runner.py', 'relevant_media.py', 'media_renderer.py', 'staged_runner.py')


def _fixed_messages():
    """Collect only literal RuntimeError messages written in this repository's code.

    Messages built from runtime data (URLs, provider text, keys) are never matched,
    so they can never be printed by the staged failure label.
    """
    found = set()
    here = os.path.dirname(os.path.abspath(__file__))
    for name in _FIXED_MESSAGE_SOURCES:
        try:
            with open(os.path.join(here, name), encoding='utf-8') as handle:
                source = handle.read()
        except OSError:
            continue
        found.update(re.findall(r"raise RuntimeError\('([^'\\]{1,160})'\)", source))
    return frozenset(found)


FIXED_MESSAGES = _fixed_messages()


def staged_failure_label(stage, exc):
    """Public, log-safe failure label: fixed stage + exception type + allow-listed literal message."""
    safe_stage = stage if stage in STAGES else 'unknown_stage'
    kind = type(exc).__name__ if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,60}', type(exc).__name__) else 'Exception'
    message = str(exc)
    detail = message if message in FIXED_MESSAGES else 'unlisted_message'
    return 'Staged failure detail: stage=' + safe_stage + ' type=' + kind + ' message=' + detail


def run_context():
    if (os.environ.get('GITHUB_REPOSITORY') != REPOSITORY
            or os.environ.get('GITHUB_REF') != 'refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME') != 'workflow_dispatch'
            or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('GITHUB_ACTOR') != 'jinny84848484-beep'
            or os.environ.get('GITHUB_ACTOR_ID') != '341766743'
            or os.environ.get('GITHUB_TRIGGERING_ACTOR') != 'jinny84848484-beep'
            or os.environ.get('PUBLIC_UPLOADS_ENABLED') != 'true'):
        raise RuntimeError('Staged execution context not authorized')
    run = os.environ.get('GITHUB_RUN_ID', '')
    attempt = os.environ.get('GITHUB_RUN_ATTEMPT', '')
    if not re.fullmatch(r'[0-9]{1,30}', run) or not re.fullmatch(r'[0-9]{1,8}', attempt):
        raise RuntimeError('Invalid staged run identity')
    signing_key=os.environ.get('STAGED_SENDER_PUBLIC_KEY','')
    from staged_transfer import unb64
    unb64(signing_key,32)
    return run, attempt, signing_key


def session_record(announcement):
    return {k: announcement[k] for k in ('run_id', 'run_attempt', 'day', 'session_id')}


def assert_waiting(ledger, day, identity, *, reserved=False):
    record = ledger['days'].get(day, {})
    if (record.get('status') != 'staged_waiting' or record.get('retry_hold') is not True
            or record.get('staging') != identity or record.get('jobs')
            or (not reserved and c.p.now().date().isoformat() != day)):
        raise RuntimeError('Staged journal changed; reconcile before retrying')
    if reserved:
        dec1_window(c.p.now())
        assert_dec1_no_conflicts(ledger, record)
        if record.get(DEC1_NAMESPACE, {}).get('identity') != identity:
            raise RuntimeError('Dec 1 staged marker changed; reconcile before retrying')
    return record


def reject_unknown_fields(jobs):
    job_fields={'id','channel','topic_key','category','title','description','sources','scenes','experiment','opening_text','visual_queries','visual_source_titles','format_version','fact_packet','fact_packet_hash'}
    source_fields={'title','url'}
    scene_fields={'kind','headline','body','narration','source_indices'}
    for job in jobs:
        if not isinstance(job,dict) or set(job)-job_fields:raise ValueError('Unknown staged job field')
        for key in ('id','channel','topic_key','category','title','description'):
            if not isinstance(job.get(key),str):raise ValueError('Invalid staged text field')
        if 'visual_source_titles' in job:c.relevant_media.validate_titles(job['visual_source_titles'])
        if 'opening_text' in job and not isinstance(job['opening_text'],str):raise ValueError('Invalid staged text field')
        if not isinstance(job.get('sources'),list) or not isinstance(job.get('scenes'),list):raise ValueError('Invalid staged schema')
        for source in job['sources']:
            if not isinstance(source,dict) or set(source)!=source_fields:raise ValueError('Unknown staged source field')
            if not all(isinstance(source[k],str) for k in source_fields):raise ValueError('Invalid staged source field')
        for scene in job['scenes']:
            if not isinstance(scene,dict) or set(scene)-scene_fields:raise ValueError('Unknown staged scene field')
            if not all(isinstance(scene.get(k),str) for k in ('kind','headline','body','narration')):raise ValueError('Invalid staged scene field')
            indices=scene.get('source_indices',[])
            if not isinstance(indices,list) or any(type(i) is not int for i in indices):raise ValueError('Invalid staged citation index')
        if 'experiment' in job:
            experiment=job['experiment']
            if not isinstance(experiment,dict) or set(experiment)-{'hook_type','topic_category'}:raise ValueError('Unknown staged experiment field')
            if not all(isinstance(v,str) for v in experiment.values()):raise ValueError('Invalid staged experiment field')


def validate_staged(jobs, day, ledger):
    # No correction, research, paid request, ledger write or media search here.
    if not isinstance(jobs, list):
        raise ValueError('Invalid staged schema')
    recent = c.recent_topics(ledger)
    slots=tuple((job['channel'],job['category']) for job in jobs)
    reject_unknown_fields(jobs)
    # The legacy validator stamps provenance while checking. Keep those synthetic
    # stamps confined to a disposable copy; the reviewer sees unstamped input.
    c.validate_batch(copy.deepcopy(jobs), day, recent, slots=slots)
    for job in jobs:
        queries = job.get('visual_queries')
        if (not isinstance(queries, list) or len(queries) != 2
                or any(not isinstance(q, str) or not 3 <= len(q) <= 100 for q in queries)):
            raise ValueError('Specific visual search queries required')
        if not isinstance(job.get('description'), str) or not job['description'].strip():
            raise ValueError('Staged description required')
        if any(not isinstance(scene.get('body'), str) for scene in job['scenes']):
            raise ValueError('Staged scene body required')
    return slots


def fetch_envelope(path, *, max_bytes=MAX_BYTES):
    if type(max_bytes) is not int or not MAX_BYTES <= max_bytes <= 1048576:
        raise ValueError("Invalid transport limit")
    # The repo and path are fixed by trusted run context, never supplied content.
    url = 'https://api.github.com/repos/' + REPOSITORY + '/contents/' + path + '?ref=main'
    try:
        result = c.http(url, headers=c.gh_headers())
    except RuntimeError as exc:
        if 'HTTP 404' in str(exc):
            return None
        raise RuntimeError('Staged envelope read failed') from None
    try:
        if (result.get('type') != 'file' or result.get('encoding') != 'base64'
                or not isinstance(result.get('size'), int) or not 0 < result['size'] <= 2 * max_bytes):
            raise ValueError()
        data = base64.b64decode(result['content'], validate=False)
        if len(data) != result['size'] or len(data) > 2 * max_bytes:
            raise ValueError()
        # Pin exact bytes to the immutable Git blob identity, not an arbitrary URL.
        blob = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if blob != result['sha']:
            raise ValueError()
        return data, blob
    except (ValueError, TypeError, KeyError):
        raise RuntimeError('Staged envelope metadata rejected') from None


def run_staged(*, reserved=False):
    run, attempt, signing_key = run_context()
    now = c.p.now()
    day = DEC1_DAY if reserved else now.date().isoformat()
    if reserved and (os.environ.get('RUN_MODE') != DEC1_MODE or attempt != '1'):
        raise RuntimeError('Dec 1 reserve requires an explicit first-run owner dispatch')
    publish_at = dec1_window(now, minimum_minutes=50) if reserved else None
    ledger, sha = c.journal_get()
    record = ledger['days'].get(day, {})
    if reserved:
        if c.fingerprint(record) != DEC1_RECORD_HASH:
            raise RuntimeError('Dec 1 prior hold no longer matches the approved record')
        assert_dec1_no_conflicts(ledger, record)
        # The exact approved hold may be staged the prior evening, never published then.
        assert_staged_start(record, day, day)
    else:
        assert_staged_start(record, day, now.date().isoformat())
    receiver = create_receiver(REPOSITORY, run, attempt, day, signing_key)
    identity = session_record(receiver.announcement)
    path = 'state/staging/' + run + '-' + attempt + '.json'
    stage = 'journal_start'
    try:
        record.setdefault('staging_history', []).append({
            'previous_status': record['status'], **identity, 'at': c.p.now().isoformat()})
        record.update(status='staged_waiting', retry_hold=True, staging=identity)
        if reserved:
            record[DEC1_NAMESPACE] = {
                'identity': identity, 'previous_record_hash': DEC1_RECORD_HASH,
                'previous_editorial_diagnostic': copy.deepcopy(record['editorial_diagnostic']),
            }
        c.journal_put(ledger, sha)  # Failure leaves original hold; no key is exposed.
        print('Staged public session: ' + json.dumps(receiver.announcement, sort_keys=True), flush=True)
        print('Staged ciphertext path: ' + path, flush=True)
        stage = 'await_envelope'
        while time.monotonic() <= receiver.deadline:
            incoming = fetch_envelope(path)
            if incoming is not None:
                envelope, blob = incoming
                stage = 'decrypt_envelope'
                jobs = receiver.receive(envelope)['jobs']
                stage = 'offline_validation'
                ledger, sha = c.journal_get()
                assert_waiting(ledger, day, identity, reserved=reserved)
                validate_staged(jobs, day, ledger)
                if reserved and (
                    c.fingerprint({'jobs':jobs}) != DEC1_PAYLOAD_HASH
                    or {job['topic_key'] for job in jobs} != DEC1_TOPICS
                    or any(tuple(job.get('visual_source_titles', ())) != DEC1_PHOTOS[job['topic_key']] for job in jobs)
                ):
                    raise RuntimeError('Dec 1 sealed inputs differ from the approved brief')
                # Read-only checks occur only after the input passes offline guards.
                stage = 'preflight'
                if not reserved:
                    if c.p.now().date().isoformat() != day:
                        raise RuntimeError('Staged batch expired before preflight')
                else:
                    dec1_window(c.p.now())
                c.preflight()
                stage = 'review_marker'
                # Re-read immediately before the durable one-shot review marker.
                ledger, sha = c.journal_get()
                record = assert_waiting(ledger, day, identity, reserved=reserved)
                slots=validate_staged(jobs, day, ledger)
                record.update(status='staged_review_submitted', retry_hold=True,
                              staging_envelope_blob=blob)
                sha = c.journal_put(ledger, sha)
                # Existing source evidence, independent factual, media/license,
                # channel, credit, narration, renderer and publication checks.
                stage = 'editorial_review'
                if reserved:
                    sha = c.review_jobs(
                        ledger, sha, day, jobs, slots=slots, photo_only=True,
                        correction_namespace=DEC1_NAMESPACE,
                    )
                    stage = 'publish'
                    assert_dec1_reviewed_pair(ledger, jobs)
                    def enforce_reservation_window(name):
                        if name not in {'publication_marker', 'completion_marker'}:
                            dec1_window(c.p.now())
                    c.publish_reviewed(
                        ledger, sha, day, slots=slots, publish_at=publish_at,
                        stage_callback=enforce_reservation_window,
                    )
                else:
                    sha = c.review_jobs(ledger, sha, day, jobs, slots=slots)
                    stage = 'publish'
                    c.publish_reviewed(ledger, sha, day, slots=slots)
                return
            time.sleep(15)
        raise RuntimeError('Staged input expired; hold remains')
    except Exception as exc:
        # Log only a fixed stage name, exception type and allow-listed literal message.
        print(staged_failure_label(stage, exc), flush=True)
        # Preserve waiting/submission markers. Never overwrite an uncertain journal
        # result, expose plaintext errors, retry providers or release the hold.
        raise RuntimeError('Staged attempt stopped; hold remains, reconcile journal') from None
    finally:
        receiver.close()


