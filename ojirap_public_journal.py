"""Explicitly project new private-editorial records to content-free public metadata."""
from __future__ import annotations

import hashlib
import re

MARKER = 'private_editorial_v1'
HASH = re.compile(r'[a-f0-9]{64}\Z')
ID = re.compile(r'[A-Za-z0-9_-]{11}\Z')
TIME = re.compile(r'20\d{2}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)\Z')
SAFE_STAGE = re.compile(r'(?:research(?:_repair(?:_2)?)?|draft|narration_correction|editorial_(?:review|fix)(?:_\d{1,2})?)\Z')
SAFE_STATES = frozenset({
    'owner_viewpoint_pending', 'reviewed', 'editorial_review_failed', 'research_completed_unusable',
    'draft_validation_failed', 'tts_submitted', 'rendered', 'upload_submitted', 'scheduled',
    'uploaded', 'complete', 'blocked_provider_quota', 'completed', 'submitted', 'narration_budget_deferred',
})
from openai_billing_guard import BILLING_BLOCK_CODES
from upload_content_guard import GUARD_CODES, SCHEME
from narration_budget import DEFER_REASONS
from shorts_safe_failure import public_failure

def topic_hash(value):
    norm = value.strip().lower()
    if re.fullmatch(r'sha256-[a-f0-9]{64}', norm):
        return norm
    return 'sha256-' + hashlib.sha256(norm.encode()).hexdigest()

def safe_text(row, key, matcher, result):
    value = row.get(key)
    if isinstance(value, str) and matcher.fullmatch(value):
        result[key] = value

def safe_state(value):
    return (isinstance(value, str) and (value in SAFE_STATES or
            any(value.endswith(suffix) and SAFE_STAGE.fullmatch(value[:-len(suffix)])
                for suffix in ('_submitted', '_completed'))))

def row_view(row):
    # Only an owner-channel row with a validated YouTube ID can become a public identity record.
    if not isinstance(row, dict) or row.get('channel') != 'ojirap':
        return None
    video_id = row.get('video_id')
    if not isinstance(video_id, str) or not ID.fullmatch(video_id):
        return None
    result = {MARKER: True, 'video_id': video_id, 'channel':'ojirap',
              'url': 'https://www.youtube.com/shorts/'+video_id}
    safe_text(row, 'channel_id', re.compile(r'UC[A-Za-z0-9_-]{22}\Z'), result)
    for key in ('at','verified_at','scheduled_for','reservation_verified_at'):
        safe_text(row, key, TIME, result)
    for key in ('topic_key','job_id'):
        value=row.get(key)
        if isinstance(value,str) and value:
            result[key] = topic_hash(value)
    # Retain opaque rendered-content evidence (not a guessable title, a raw
    # opening or the unpublished editorial content) across runner restarts.
    evidence = row.get('upload_content')
    if isinstance(evidence, dict) and evidence.get('channel_id') == result.get('channel_id') and result.get('channel_id'):
        day = evidence.get('day')
        content = {}
        if (isinstance(day, str) and re.fullmatch(r'20\d{2}-\d\d-\d\d', day)
                and evidence.get('opening_scheme') == SCHEME):
            for field in ('video_sha256', 'opening_key'):
                safe_text(evidence, field, HASH, content)
        if len(content) == 2:
            result['upload_content'] = dict(content, day=day, channel_id=result['channel_id'], opening_scheme=SCHEME)
    category=row.get('category')
    if isinstance(category,str) and category in {'technology','entertainment','sports','politics','science','culture','internet','society','business','film','music'}:
        result['category']=category
    return result

def day_view(record):
    result = {MARKER: True}
    status = record.get('status')
    if safe_state(status):result['status'] = status
    for key in ('scheduled_for','created_at','completed_at'):
        safe_text(record,key,TIME,result)
    for key in ('retry_hold',):
        if type(record.get(key)) is bool: result[key]=record[key]
    if type(record.get('narration_defer_count')) is int and 1 <= record['narration_defer_count'] <= 2:
        result['narration_defer_count']=record['narration_defer_count']
    reason=record.get('narration_defer_reason')
    if isinstance(reason,str) and reason in DEFER_REASONS:result['narration_defer_reason']=reason
    if record.get('completion_reason') == 'no_photo_topics':
        result['completion_reason']='no_photo_topics'
    safe_text(record,'active_stage',SAFE_STAGE,result)
    diagnostic = public_failure(record.get('last_failure'))
    if diagnostic: result['last_failure'] = diagnostic
    preview = record.get('draft_preview_state')
    if preview in ('submitted', 'completed'): result['draft_preview_state'] = preview
    checkpoints={}
    for label, old in record.get('checkpoints',{}).items():
        if not isinstance(label,str) or not SAFE_STAGE.fullmatch(label) or not isinstance(old,dict):
            continue
        item={}
        if safe_state(old.get('status')):item['status']=old['status']
        if isinstance(old.get('reason'),str) and old['reason'] in BILLING_BLOCK_CODES:item['reason']=old['reason']
        for key in ('request_hash','sha256'):safe_text(old,key,HASH,item)
        for key in ('at','blocked_at','completed_at'):safe_text(old,key,TIME,item)
        if type(old.get('attempts')) is int and 1<=old['attempts']<=2:item['attempts']=old['attempts']
        if type(old.get('usable')) is bool:item['usable']=old['usable']
        checkpoints[label]=item
    if checkpoints:result['checkpoints']=checkpoints
    if 'scheduled_uploads' in record:
        result['scheduled_uploads']=[x for row in record['scheduled_uploads'] if (x:=row_view(row))]
    counts = record.get('content_guard_blocks')
    if isinstance(counts, dict):
        safe = {k:n for k,n in counts.items() if k in GUARD_CODES and type(n) is int and 1<=n<=20}
        if safe: result['content_guard_blocks'] = safe
    for key in ('editorial_exclusions','editorial_fixes','owner_viewpoint_missing'):
        if isinstance(record.get(key),list):result[key+'_count']=len(record[key])
        elif type(record.get(key+'_count')) is int and 0<=record[key+'_count']<=20:result[key+'_count']=record[key+'_count']
    return result

def view(ledger):
    # Preserve old rows without rewriting history. Only opt-in records use this schema.
    days={day:day_view(rec) if isinstance(rec,dict) and rec.get(MARKER) is True else rec
          for day,rec in ledger.get('days',{}).items()}
    pubs=[]
    for row in ledger.get('publications',[]):
        if isinstance(row,dict) and row.get(MARKER) is True:
            trimmed=row_view(row)
            if trimmed: pubs.append(trimmed)
        else: pubs.append(row)
    return {**ledger,'days':days,'publications':pubs}
