import copy
import datetime as dt
import io
import unittest
from contextlib import ExitStack, redirect_stdout
from unittest.mock import patch

import cloud_runner as c
import staged_runner as r
import staged_transfer as s
from test_staged_runner import ENV

DAY = r.DEC1_DAY
NOW = dt.datetime(2026, 11, 30, 23, tzinfo=c.SEOUL)
PINNED_RECORD = {"scheduled_for":"2026-11-30T23:00:00Z","checkpoints":{"research":{"status":"completed","request_hash":"c88cff4ef6cda2672e7701acf62e0e29dbab901aa4d6661fed91bc6e0a9bec62","attempts":1,"at":"2026-11-30T17:28:45.197648+09:00","usable":True,"sha256":"4a9ea4b47fe3f2e2cdf47bc8eec8b163771915d19021dfd729152d93f9934f37","completed_at":"2026-11-30T17:29:30.095746+09:00"},"research_repair":{"status":"completed","request_hash":"cd6f422b8a849d9a8a3a97838069dd277e9def7f522d7c81a36b060429fa33a3","attempts":1,"at":"2026-11-30T17:29:31.738422+09:00","usable":True,"sha256":"5fa011732b2a1f37bb2ba5a118e619902f4d055810c930f531c4cf8ea835d13d","completed_at":"2026-11-30T17:29:51.386030+09:00"},"research_repair_2":{"status":"completed","request_hash":"1be234c6cde003d2a8769332c83ca808d49525053e19ebf25a45ad2058a6cb3e","attempts":1,"at":"2026-11-30T17:29:52.971671+09:00","usable":True,"sha256":"7663c0e28ee34f1627e2fb6eeb450abc2b35c6e2ec2f3ba33aa88c57e6c8b2f6","completed_at":"2026-11-30T17:30:34.360101+09:00"},"draft":{"status":"completed","request_hash":"0a04b14c5f47293bc66c1ed88835195136316ead55906e37b9a11f6bd5224c42","attempts":1,"at":"2026-11-30T17:30:36.059517+09:00","usable":True,"sha256":"6e7be17dec54be1293e2ecf92c1b3a6600da0f8d4a24d5dd060b1a8bedc6f990","completed_at":"2026-11-30T17:31:00.412442+09:00"},"editorial_review_0":{"status":"completed","request_hash":"8512e966cb8f60a0ce26f0449a1fb7e240bc99d645f6b5ae3c6909ccf7e1f9ea","attempts":1,"at":"2026-11-30T17:31:04.359096+09:00","usable":True,"sha256":"201a1b9cafb4ff3fb65fa62cc88ff38c93bd106aaab7534dc1e057aa6e0206d8","completed_at":"2026-11-30T17:31:15.169596+09:00"},"editorial_review_1":{"status":"completed","request_hash":"1cecc8aef2568dcf8dbb94fda2d9d9bd39b1c2333cb9d169f25e5bd6e93f13c7","attempts":1,"at":"2026-11-30T17:31:16.532202+09:00","usable":True,"sha256":"4a85d6cf6fb5ae12a4f5acb7b2688a9aa3883352c565e251d8ed41a11d1954cd","completed_at":"2026-11-30T17:31:30.196438+09:00"}},"status":"editorial_review_failed","active_stage":"editorial_review_1","review_input_hash":"b88afef903625e374cd61987539319dc15f55ef6dea7f49d1ca68721ef19574d","retry_hold":True,"editorial_diagnostic":{"status":"FAIL","issues":[{"code":"factual_claim","job_index":0,"scene_index":0},{"code":"factual_claim","job_index":1,"scene_index":1},{"code":"insufficient_media","job_index":1,"scene_index":-1}],"excluded":[],"fixes":[],"source_count":3,"candidate_count":7,"input_hash":"b88afef903625e374cd61987539319dc15f55ef6dea7f49d1ca68721ef19574d"}}

def fixture_jobs():
    return [{'id': f'{DAY}-{topic}', 'topic_key': topic, 'category':'society',
             'channel':'ojirap', 'visual_source_titles':list(r.DEC1_PHOTOS[topic])}
            for topic in sorted(r.DEC1_TOPICS)]

class Dec1ReservedRecoveryTests(unittest.TestCase):
    def start(self, stack, *, jobs=None, now=NOW, amend=None, env=None):
        signer=s.Ed25519PrivateKey.generate()
        receiver=s.create_receiver(r.REPOSITORY,'123','1',DAY,s.public(signer))
        jobs = fixture_jobs() if jobs is None else jobs
        envelope=s.seal_batch(receiver.announcement,{'jobs':jobs},signer)
        ledger={'days':{DAY:copy.deepcopy(PINNED_RECORD)},'publications':[], 'additional_batches':{}}
        if amend:amend(ledger)
        stack.enter_context(patch.dict(r.os.environ,{**ENV, 'RUN_MODE':r.DEC1_MODE,
                            'STAGED_SENDER_PUBLIC_KEY':s.public(signer), **(env or {})}))
        stack.enter_context(patch.object(c.p,'now',return_value=now))
        stack.enter_context(patch.object(r,'DEC1_PAYLOAD_HASH',c.fingerprint({'jobs': fixture_jobs()})))
        stack.enter_context(patch.object(r,'create_receiver',return_value=receiver))
        stack.enter_context(patch.object(r,'fetch_envelope',return_value=(envelope,'blob')))
        stack.enter_context(patch.object(c,'journal_get',side_effect=lambda:(copy.deepcopy(ledger),'sha')))
        put=stack.enter_context(patch.object(c,'journal_put'))
        def save(value,sha):
            ledger.clear();ledger.update(copy.deepcopy(value));return 'next-sha'
        put.side_effect=save
        preflight=stack.enter_context(patch.object(c,'preflight'))
        valid=stack.enter_context(patch.object(r,'validate_staged',return_value=(('ojirap','society'),)*2))
        review=stack.enter_context(patch.object(c,'review_jobs'))
        real_publish=c.publish_reviewed
        publish=stack.enter_context(patch.object(c,'publish_reviewed'))
        check=stack.enter_context(patch.object(c,'parse_editorial_review',return_value={'status':'PASS'}))
        upload=stack.enter_context(patch.object(c,'upload'))
        stack.enter_context(redirect_stdout(io.StringIO()))
        return locals()

    def test_pinned_record_checksum_and_exact_schedule(self):
        self.assertEqual(c.fingerprint(PINNED_RECORD),r.DEC1_RECORD_HASH)
        self.assertEqual(c.youtube_time(c.morning_release(DAY)),PINNED_RECORD['scheduled_for'])
        with ExitStack() as stack:
            t=self.start(stack)
            def pass_review(l,sha,day,jobs,**kw):
                self.assertTrue(kw['photo_only'])
                self.assertEqual(kw['correction_namespace'],r.DEC1_NAMESPACE)
                self.assertEqual(l['days'][day]['checkpoints'],PINNED_RECORD['checkpoints'])
                self.assertEqual(l['days'][day]['status'],'staged_review_submitted')
                t['publish'].assert_not_called()
                t['upload'].assert_not_called()
                l['days'][day].update(status='reviewed',jobs=jobs,review='PASS',media={})
                return 'reviewed-sha'
            t['review'].side_effect=pass_review
            r.run_staged(reserved=True)
            self.assertEqual(t['publish'].call_count,1)
            self.assertEqual(c.youtube_time(t['publish'].call_args.kwargs['publish_at']),PINNED_RECORD['scheduled_for'])
            t['check'].assert_called_once()
            self.assertEqual(t['ledger']['days'][DAY][r.DEC1_NAMESPACE]['previous_editorial_diagnostic'],PINNED_RECORD['editorial_diagnostic'])

    def test_failing_review_or_one_exclusion_never_publishes_or_uploads(self):
        for mode in ('throws','excluded','decision-fail'):
            with self.subTest(mode=mode), ExitStack() as stack:
                t=self.start(stack)
                def fail_review(l,sha,day,jobs,**kw):
                    if mode=='throws':raise RuntimeError('review failed')
                    l['days'][day].update(status='reviewed', jobs=jobs, review='result',media={},
                                          editorial_exclusions=['one'] if mode=='excluded' else [])
                    return 'sha'
                t['review'].side_effect=fail_review
                if mode=='decision-fail':t['check'].return_value={'status':'FAIL'}
                with self.assertRaisesRegex(RuntimeError,'hold remains'):
                    r.run_staged(reserved=True)
                t['publish'].assert_not_called()
                t['upload'].assert_not_called()

    def test_invalid_envelope_topic_and_context_stop_before_paid_work(self):
        jobs=fixture_jobs()
        jobs[0]['topic_key']='wrong-topic'
        with ExitStack() as stack:
            t=self.start(stack,jobs=jobs)
            with self.assertRaisesRegex(RuntimeError,'hold remains'):
                r.run_staged(reserved=True)
            for name in ('preflight','review','publish','upload'):t[name].assert_not_called()
        for kwargs in [
            {'env':{'GITHUB_RUN_ATTEMPT':'2'}},
            {'env':{'RUN_MODE':'stage_produce'}},
            {'now':c.morning_release(DAY)-dt.timedelta(minutes=49)},
            {'amend':lambda l:l['days'][DAY].update(scheduled_uploads=[{}])},
            {'amend':lambda l:l['publications'].append({'channel':'ojirap','job_id':DAY+'-exists'})},
            {'amend':lambda l:l['additional_batches'].update(held={'production_date':DAY})},
        ]:
            with self.subTest(kwargs=kwargs), ExitStack() as stack:
                t=self.start(stack,**kwargs)
                with self.assertRaises(RuntimeError):
                    r.run_staged(reserved=True)
                for name in ('put','preflight','review','publish','upload'):t[name].assert_not_called()

    def test_window_is_checked_again_before_upload(self):
        with ExitStack() as stack:
            t=self.start(stack)
            def pass_review(l,sha,day,jobs,**kw):
                l['days'][day].update(status='reviewed',jobs=jobs,review='PASS',media={})
                return 'sha'
            t['review'].side_effect=pass_review
            def last_moment(*a,**kw):
                with patch.object(c.p,'now',return_value=c.morning_release(DAY)-dt.timedelta(minutes=4)):
                    kw['stage_callback']('upload')
                t['upload']()
            t['publish'].side_effect=last_moment
            with self.assertRaisesRegex(RuntimeError,'hold remains'):
                r.run_staged(reserved=True)
            t['upload'].assert_not_called()
