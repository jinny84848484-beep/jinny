"""Public journal/CI diagnostics: a closed vocabulary, never raw exceptions."""
import datetime as dt
import os
import re
from contextvars import ContextVar
from urllib.error import HTTPError, URLError

MESSAGES = {
    'unknown': 'Unexpected failure; reconcile before a retry',
    'validation': 'Input or result did not satisfy validation',
    'missing_file': 'Required local file was not found',
    'permission': 'Required operation was not permitted',
    'timeout': 'An operation exceeded its timeout',
    'transport': 'External transport failed; reconcile any submitted work',
    'ledger_conflict': 'Journal version conflicted; reconcile before retry',
    'provider_auth': 'External service rejected authentication or authorization',
    'provider_rate': 'External service rate-limited the request',
    'provider_server': 'External service reported a server failure',
    'interrupted': 'A prior external operation may already have been submitted',
    'checkpoint': 'Saved checkpoint is missing or inconsistent',
    'schedule_mismatch': 'Release plan or active reservation differs from the expected slot',
    'media_unverified': 'Media relevance was not verified',
    'nothing_publishable': 'No reviewed story satisfies publication requirements',
    'editorial_hold': 'Editorial review did not pass; batch held for a new draft',
    'prior_hold': 'A completed production check is on hold; inspect the saved cause',
    'invalid_mode': 'Unsupported Ojirap missing-viewpoint mode',
    'account_config': 'Required service configuration is missing or invalid',
}
STAGES = frozenset({'slot','ledger','approval','preflight','research','draft','review','media','render','upload'})
_PHASE = ContextVar('shorts_phase', default=('slot',None))
_DAY = re.compile(r'20[0-9]{2}-[0-9]{2}-[0-9]{2}\Z')
_STAMP = re.compile(r'20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z')
_PUBLISH = {'publish_validation':'review','download':'media','job_files':'render','tts_marker':'render',
            'render':'render','render_marker':'render','channel_verification':'upload',
            'upload_marker':'upload','upload':'upload','publication_marker':'upload','completion_marker':'ledger'}

def mark(stage, day=None):
    _PHASE.set((stage, day if day is not None else _PHASE.get()[1]))

def reset(stage='slot'):
    _PHASE.set((stage,None))

def publish_stage(name):
    if name in _PUBLISH:
        mark(_PUBLISH[name])

def metadata_only(record, marker):
    return (isinstance(record,dict) and record.get(marker) is True
            and record.get('status') in (None,'owner_viewpoint_pending')
            and set(record) <= {marker,'status','draft_preview_state','last_failure'})

def public_failure(row):
    if not isinstance(row,dict):
        return None
    phase,code,at = (row.get(k) for k in ('stage','cause','at'))
    if (not isinstance(phase,str) or phase not in STAGES or not isinstance(code,str)
            or code not in MESSAGES or not isinstance(at,str) or not _STAMP.fullmatch(at)):
        return None
    safe = {'stage':phase,'cause':code,'message':MESSAGES[code],'at':at,'exit_code':47}
    http = row.get('http_status')
    if type(http) is int and 400 <= http < 600:
        safe['http_status'] = http
    return safe

def http_status(exc):
    if isinstance(exc,HTTPError) and type(exc.code) is int:
        return exc.code
    match = re.match(r'^(?:[a-z0-9.-]+ HTTP ([0-9]{3})|HTTP ([0-9]{3}) https://)',str(exc))
    return int(match.group(1) or match.group(2)) if match else None

def cause(exc):
    msg = str(exc)
    if msg == 'Invalid Ojirap missing-viewpoint mode': return 'invalid_mode'
    if msg == 'Direct media relevance is not verified': return 'media_unverified'
    if msg == 'No reviewed story is publishable; batch held': return 'nothing_publishable'
    if msg == 'Editorial review did not pass; batch held': return 'editorial_hold'
    if msg == 'Completed production check is on hold; inspect the saved diagnostic before resuming': return 'prior_hold'
    if msg.startswith(('Missing required environment:', 'Missing required preflight configuration:')): return 'account_config'
    if msg.startswith(('Interrupted external request:', 'Private production interruption:')): return 'interrupted'
    if msg.startswith(('Completed stage checkpoint unavailable;', 'Stage checkpoint input changed;', 'Ojirap pending research integrity mismatch;')): return 'checkpoint'
    if msg.startswith(('Batch scheduling plan mismatch;', 'Existing target-date batch has a different delivery plan', 'Prior-day reservation window closed after rendering;')): return 'schedule_mismatch'
    status = http_status(exc)
    if status is not None:
        if 'api.github.com' in msg[:40] and status == 409: return 'ledger_conflict'
        if status in (401,403): return 'provider_auth'
        if status == 429: return 'provider_rate'
        if 500 <= status < 600: return 'provider_server'
    if isinstance(exc,TimeoutError): return 'timeout'
    if isinstance(exc,PermissionError): return 'permission'
    if isinstance(exc,FileNotFoundError): return 'missing_file'
    if isinstance(exc,(ConnectionError,URLError)) or msg in {
            'Network request failed', 'Network request failed; submission state must be reconciled'}: return 'transport'
    if isinstance(exc,(ValueError,KeyError)): return 'validation'
    return 'unknown'

def summary(line):
    path = os.environ.get('OJIRAP_SAFE_STATUS_FILE')
    if path:
        try:
            with open(path,'a',encoding='utf-8') as stream:
                stream.write(line+'\n')
        except OSError:
            pass
    else:
        print(line,flush=True)

def report(exc,read,write,marker):
    stage,day = _PHASE.get()
    row = public_failure({'stage':stage,'cause':cause(exc),'http_status':http_status(exc),
                          'at':dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
    if row is None:
        return
    suffix = ' | HTTP '+str(row['http_status']) if 'http_status' in row else ''
    summary('exit 47 | '+row['stage']+' | '+row['cause']+suffix+' | '+row['message'])
    if not isinstance(day,str) or not _DAY.fullmatch(day):
        return
    try:
        ledger,sha = read()
        record = ledger['days'].setdefault(day,{marker:True})
        if record.get(marker) is not True:
            summary('exit 47 | legacy journal record not changed')
            return
        if row['cause'] == 'prior_hold' and public_failure(record.get('last_failure')):
            return
        record['last_failure'] = row
        write(ledger,sha)
    except Exception:
        summary('exit 47 | journal diagnostic write unconfirmed; no retry')
