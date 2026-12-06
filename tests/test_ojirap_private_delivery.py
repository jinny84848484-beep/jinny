import base64
import copy
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cloud_runner as c
import ojirap_public_journal as journal
import owner_viewpoint as opinions

DAY='2026-12-07'
BODY='공개하면 안 되는 가상의 승인 문구입니다.'
SECOND='두 번째 가상 문구도 공개하면 안 됩니다.'
KEYS=('fixture-one','fixture-two')
PACKET={'day':DAY,'approved_by':'CEO','viewpoints':[
    {'topic_key':KEYS[0],'narration':BODY},{'topic_key':KEYS[1],'narration':SECOND}]}
NOW=dt.datetime(2026,12,6,14,0,tzinfo=c.SEOUL)
VIDEO='0123456789a'

class HostedPrivacy(unittest.TestCase):
    def test_exact_packet_for_release_date_and_two_topics(self):
        with patch.dict(os.environ,{'OJIRAP_HOSTED_PRIVATE':'1','OJIRAP_VIEWPOINT_PACKET':json.dumps(PACKET)}):
            approved=opinions.read(DAY)
            self.assertEqual(approved,{KEYS[0]:BODY,KEYS[1]:SECOND})
            self.assertEqual(opinions.read('2026-12-06'),{})
            for key,voice in approved.items():
                self.assertTrue(opinions.exact({'topic_key':key,'scenes':[{'kind':'opinion','narration':voice}]},approved))
                self.assertFalse(opinions.exact({'topic_key':key,'scenes':[{'kind':'opinion','narration':voice+' 다릅니다.'}]},approved))

    def test_missing_private_input_cannot_fall_back_to_public_checkout_or_pay(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            c.p.write(root/'directives'/'ojirap'/'viewpoints'/(DAY+'.json'),PACKET)
            conf={'OJIRAP_HOSTED_PRIVATE':'1','OJIRAP_VIEWPOINT_PACKET':'','PUBLIC_UPLOADS_ENABLED':'true','GITHUB_EVENT_NAME':'workflow_dispatch','OJIRAP_MISSING_VIEWPOINT_MODE':'hold'}
            with patch.dict(os.environ,conf),patch.object(c.p,'ROOT',root),patch.object(c.p,'now',return_value=NOW), \
                 patch.object(c,'journal_get',return_value=({'days':{},'publications':[]},None)),patch.object(c,'ojirap_upcoming_room',return_value=True), \
                 patch.object(c,'openai') as ai,patch.object(c,'preflight') as pre:
                self.assertEqual(opinions.read(DAY),{})
                self.assertEqual(c.produce(schedule_tomorrow=True),'owner_viewpoint_pending')
                ai.assert_not_called();pre.assert_not_called()

    def test_reviewed_jobs_and_prompt_data_never_enter_real_serialized_public_write(self):
        row={journal.MARKER:True,'video_id':VIDEO,'channel':'ojirap','topic_key':KEYS[0],
             'job_id':'2026-12-07-ojirap-test','title':'DRAFT_ONLY_TITLE','description':BODY,
             'url':'https://example.org/RAW','at':NOW.isoformat(),'scheduled_for':'2026-12-06T23:00:00Z'}
        rec={journal.MARKER:True,'status':'reviewed','jobs':[{'scenes':[{'narration':BODY}]}],
             'media':{'private':SECOND},'viewpoint_research':{'manifest':BODY},
             'editorial_fixes':[{'narration':SECOND}],'scheduled_uploads':[row],
             'checkpoints':{'draft':{'status':'completed','sha256':'f'*64,'attempts':1,'prompt':BODY}}}
        legacy={'status':'complete','jobs':[{'title':'PRESERVE_LEGACY'}]}
        ledger={'days':{DAY:rec,'2026-11-12':legacy},'publications':[row],'additional_batches':{}}
        original=copy.deepcopy(ledger)
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':'owner/repo','GITHUB_TOKEN':'fixture'}), \
             patch.object(c,'http',return_value={'content':{'sha':'fixture'}}) as transport:
            c.journal_put(ledger,'prior')
        raw=base64.b64decode(transport.call_args.args[1]['content']).decode()
        pub=json.loads(raw)
        for forbidden in (BODY,SECOND,'DRAFT_ONLY_TITLE','https://example.org/RAW',KEYS[0]):
            self.assertNotIn(forbidden,raw)
        self.assertEqual(pub['days'][DAY]['scheduled_uploads'][0]['video_id'],VIDEO)
        self.assertEqual(pub['days'][DAY]['editorial_fixes_count'],1)
        self.assertEqual(pub['days'][DAY]['checkpoints']['draft']['sha256'],'f'*64)
        self.assertEqual(pub['days']['2026-11-12'],legacy)
        self.assertEqual(pub,journal.view(pub))
        self.assertTrue(c.topic_is_recent(KEYS[0],'ojirap',c.recent_topics(pub)))
        self.assertEqual(ledger,original)

    def test_no_public_artifact_or_raw_output_for_normal_hosted_run(self):
        workflow=(Path(__file__).resolve().parents[1]/'.github'/'workflows'/'shorts.yml').read_text()
        self.assertIn("secrets.OJIRAP_VIEWPOINT_PACKET",workflow)
        self.assertIn('OJIRAP_HOSTED_PRIVATE=1 python cloud_runner.py "$RUN_MODE" >"$private_log" 2>&1',workflow)
        self.assertEqual(workflow.count('actions/upload-artifact@'),1)
        paths=[line.strip() for line in workflow.splitlines() if line.strip().startswith('path:')]
        self.assertEqual(paths,['path: ${{ runner.temp }}/ojirap-unapproved-preview.enc.json'])
