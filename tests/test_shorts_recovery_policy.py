import datetime as dt
import io
import os
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import URLError

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
import additional_transport as transport
import cloud_runner as oj
import ojirap_public_journal as journal
import shorts_safe_failure as diagnostics
import staged_transfer
import world_kitchen.daily as kitchen

DAY = '2026-12-07'


class PreviewTests(unittest.TestCase):
    def test_missing_regular_opinion_holds_without_providers(self):
        now = dt.datetime(2026,12,6,17,tzinfo=oj.SEOUL)
        ledger = {'days':{},'publications':[]}
        with patch.dict(os.environ,{'OJIRAP_HOSTED_PRIVATE':'1','PUBLIC_UPLOADS_ENABLED':'true'},clear=True), \
             patch.object(oj.p,'now',return_value=now), patch.object(oj,'journal_get',return_value=(ledger,'sha')), \
             patch.object(oj,'ojirap_upcoming_room',return_value=True), patch.object(oj,'reconcile_scheduled',return_value='sha'), \
             patch.object(oj,'preflight') as preflight, patch.object(oj,'openai') as provider, patch.object(oj,'upload') as upload, \
             patch.object(oj.failure,'summary') as message:
            self.assertEqual(oj.produce(schedule_tomorrow=True),'owner_viewpoint_pending')
            self.assertEqual(message.call_count, 2)
            message.assert_called_with('shorts_result channel=ojirap release_date=2026-12-07 outcome=owner_viewpoint_pending')
            with self.assertRaises(oj.owner_viewpoint.ViewpointPending):
                oj.produce(schedule_tomorrow=True,expected_day=DAY)
        preflight.assert_not_called()
        provider.assert_not_called()
        upload.assert_not_called()

    def test_opt_in_without_recipient_does_not_spend(self):
        with patch.dict(os.environ,{'OJIRAP_MISSING_VIEWPOINT_MODE':'auto_draft'},clear=True), \
             patch.object(oj,'openai') as provider, patch.object(oj,'journal_put') as save, patch.object(oj.failure,'summary'):
            self.assertEqual(oj.missing_viewpoint(DAY,{'days':{}},'sha',{}),'owner_viewpoint_pending')
        provider.assert_not_called()
        save.assert_not_called()

    def test_opt_in_builds_encrypted_draft_once_and_never_uploads_video(self):
        private = X25519PrivateKey.generate()
        ledger = {'days':{}}
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)/'preview.enc.json'
            conf = {'OJIRAP_MISSING_VIEWPOINT_MODE':'auto_draft','OJIRAP_PREVIEW_PUBLIC_KEY':staged_transfer.public(private),
                    'OJIRAP_PREVIEW_ARTIFACT':str(output),'GITHUB_RUN_ID':'1234'}
            with patch.dict(os.environ,conf,clear=True), patch.object(oj,'journal_put',return_value='new-sha') as save, \
                 patch.object(oj,'openai',return_value=('draft-private-sentinel',[])) as provider, \
                 patch.object(oj,'upload') as upload, patch.object(oj.media_renderer,'render') as render, patch.object(oj.failure,'summary'):
                self.assertEqual(oj.missing_viewpoint(DAY,ledger,'sha',{}),'draft_preview_only')
                self.assertEqual(oj.missing_viewpoint(DAY,ledger,'sha',ledger['days'][DAY]),'owner_viewpoint_pending')
            self.assertEqual(save.call_count,2)
            provider.assert_called_once()
            upload.assert_not_called()
            render.assert_not_called()
            self.assertNotIn(b'draft-private-sentinel', output.read_bytes())
            ctx = {'purpose':'ojirap-unapproved-preview-v1','release_date':DAY,'run_id':'1234'}
            plain = transport.decrypt_recovery(output.read_bytes(),private,ctx)
            with zipfile.ZipFile(io.BytesIO(plain)) as bundle:
                self.assertEqual(bundle.namelist(),['unapproved-preview.json'])
                self.assertIn(b'draft-private-sentinel',bundle.read('unapproved-preview.json'))
            record = ledger['days'][DAY]
            self.assertTrue(diagnostics.metadata_only(journal.day_view(record),journal.MARKER))
            self.assertFalse(diagnostics.metadata_only({**record,'scheduled_uploads':[]},journal.MARKER))


class QueueTests(unittest.TestCase):
    def probe(self, cron, created, now, expected):
        env = {'GITHUB_EVENT_NAME':'schedule','GITHUB_RUN_ID':'1234','GITHUB_TOKEN':'test',
               'GITHUB_REPOSITORY':'example/test','KITCHEN_SCHEDULE':cron}
        response = {'event':'schedule','head_branch':'main','id':1234,'created_at':created}
        with patch.dict(os.environ,env,clear=True), patch.object(kitchen,'http',return_value=response), \
             patch.object(kitchen,'run',return_value='scheduled') as run, redirect_stdout(io.StringIO()):
            self.assertEqual(kitchen.run_schedule_tomorrow(now),expected)
        if expected == 'scheduled':
            run.assert_called_once_with(now,target_date=dt.date(2026,12,7))
        else:
            run.assert_not_called()

    def test_noon_primary_remains_usable_after_nine_hour_delay(self):
        self.probe('7 3 * * *','2026-12-06T12:20:00Z',dt.datetime(2026,12,6,21,27,tzinfo=kitchen.KST),'scheduled')

    def test_delayed_evening_backup_still_prepares_same_day_release_overnight(self):
        # 2026-12-10: GitHub delayed schedules 10-13 hours; overnight runs now still count.
        self.probe('7 12 * * *','2026-12-06T20:00:00Z',dt.datetime(2026,12,7,5,2,tzinfo=kitchen.KST),'scheduled')

    def test_after_late_cutoff_never_starts_paid_work_before_window(self):
        self.probe('7 12 * * *','2026-12-06T22:30:00Z',dt.datetime(2026,12,7,7,30,tzinfo=kitchen.KST),'before_window')

    def test_same_date_but_after_hard_cutoff_never_starts_paid_work(self):
        self.probe('7 3 * * *','2026-12-06T13:55:00Z',dt.datetime(2026,12,6,23,11,tzinfo=kitchen.KST),'prior_day_window_closed')


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        token = diagnostics._PHASE.set(('slot',None))
        self.addCleanup(diagnostics._PHASE.reset,token)

    def test_code47_preserves_active_upload_and_masks_provider_text(self):
        row = {journal.MARKER:True,'status':'upload_submitted','retry_hold':True}
        data = {'days':{DAY:row}}
        diagnostics.mark('upload',DAY)
        writer = Mock()
        with patch.object(diagnostics,'summary') as log:
            diagnostics.report(RuntimeError('api.example.com HTTP 503 private-sentinel'),Mock(return_value=(data,'fresh-sha')),writer,journal.MARKER)
        writer.assert_called_once_with(data,'fresh-sha')
        self.assertEqual(row['status'],'upload_submitted')
        self.assertTrue(row['retry_hold'])
        self.assertEqual(row['last_failure']['stage'],'upload')
        self.assertEqual(row['last_failure']['cause'],'provider_server')
        self.assertEqual(row['last_failure']['http_status'],503)
        self.assertNotIn('private-sentinel',str(log.call_args))
        self.assertNotIn('private-sentinel',str(journal.day_view(row)))

    def test_prior_production_hold_preserves_the_original_failure(self):
        original = diagnostics.public_failure({
            'stage': 'review', 'cause': 'editorial_hold', 'at': '2026-12-12T00:34:19Z',
        })
        record = {journal.MARKER: True, 'status': 'editorial_review_failed',
                  'retry_hold': True, 'last_failure': original.copy()}
        data = {'days': {DAY: record}}
        exc = RuntimeError('Completed production check is on hold; inspect the saved diagnostic before resuming')
        diagnostics.mark('ledger', DAY)
        writer = Mock()
        with patch.object(diagnostics, 'summary') as log:
            diagnostics.report(exc, Mock(return_value=(data, 'fresh-sha')), writer, journal.MARKER)
        self.assertEqual(journal.day_view(record)['last_failure'], original)
        self.assertIn('ledger | prior_hold', str(log.call_args))
        self.assertTrue(record['retry_hold'])
        writer.assert_not_called()

    def test_prior_production_hold_records_its_cause_without_a_saved_diagnostic(self):
        record = {journal.MARKER: True, 'status': 'editorial_review_failed', 'retry_hold': True}
        data = {'days': {DAY: record}}
        exc = RuntimeError('Completed production check is on hold; inspect the saved diagnostic before resuming')
        diagnostics.mark('ledger', DAY)
        writer = Mock()
        with patch.object(diagnostics, 'summary'):
            diagnostics.report(exc, Mock(return_value=(data, 'fresh-sha')), writer, journal.MARKER)
        self.assertEqual(journal.day_view(record)['last_failure']['cause'], 'prior_hold')
        writer.assert_called_once_with(data, 'fresh-sha')

    def test_real_ojirap_network_wrapper_classifies_without_raw_reason(self):
        with patch.object(oj.urllib.request,'urlopen',side_effect=URLError('mock-private-network-detail')):
            with self.assertRaises(RuntimeError) as error:
                oj.http('https://example.invalid/unused')
        self.assertEqual(diagnostics.cause(error.exception),'transport')
        self.assertEqual(diagnostics.cause(RuntimeError('Network request failed; arbitrary message')),'unknown')
        self.assertEqual(diagnostics.cause(RuntimeError('Editorial review did not pass; batch held')),'editorial_hold')
        diagnostics.mark('research',DAY)
        data = {'days':{DAY:{journal.MARKER:True,'status':'research_submitted'}}}
        write = Mock()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'OJIRAP_SAFE_STATUS_FILE':str(Path(tmp)/'safe.log')}):
            diagnostics.report(error.exception,Mock(return_value=(data,'sha')),write,journal.MARKER)
            safe_text = (Path(tmp)/'safe.log').read_text()
        self.assertIn('research | transport',safe_text)
        self.assertNotIn('mock-private-network-detail',safe_text)
        self.assertNotIn('submission state must be reconciled',safe_text)
        write.assert_called_once_with(data,'sha')
        row = journal.day_view(data['days'][DAY])
        self.assertEqual(row['last_failure']['cause'],'transport')
        self.assertEqual(row['status'],'research_submitted')

    def test_no_verified_day_has_no_ledger_write(self):
        with patch.object(diagnostics,'summary') as log:
            read,write = Mock(),Mock()
            diagnostics.report(TimeoutError('private URL'),read,write,journal.MARKER)
        read.assert_not_called()
        write.assert_not_called()
        self.assertIn('timeout',str(log.call_args))
        self.assertNotIn('private URL',str(log.call_args))

    def test_legacy_ledger_is_not_overwritten(self):
        data = {'days':{DAY:{'status':'reviewed','legacy':'legacy value'}}}
        diagnostics.mark('review',DAY)
        write = Mock()
        with patch.object(diagnostics,'summary'):
            diagnostics.report(RuntimeError('unknown event'),Mock(return_value=(data,'sha')),write,journal.MARKER)
        write.assert_not_called()
        self.assertNotIn('last_failure',data['days'][DAY])

    def test_public_projection_rejects_unknown_fields_and_rebuilds_message(self):
        unsafe = {'stage':'secret-stage','cause':'provider_auth','message':'leak','at':'2026-12-07T04:00:00Z'}
        self.assertNotIn('last_failure',journal.day_view({'last_failure':unsafe}))
        unsafe['stage'] = 'preflight'
        masked = journal.day_view({'last_failure':unsafe})['last_failure']
        self.assertEqual(masked['message'],diagnostics.MESSAGES['provider_auth'])
