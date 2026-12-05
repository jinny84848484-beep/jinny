import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cloud_runner as c
import owner_viewpoint as ov
from test_ojirap_only import active, DAY

VOICE = '저라면 시행일보다 실제로 달라지는 금액부터 확인하겠어요.'


class ViewpointGuard(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(patch.object(c.p, 'ROOT', self.root))
        self.enterContext(patch.object(c.p, 'cfg', return_value={'channels': {'ojirap': {'channel_id': 'fixture'}}}))
        self.path = self.root / 'directives' / 'ojirap' / 'viewpoints' / (DAY + '.json')
        self.path.parent.mkdir(parents=True)
        self.jobs = active()
        self.job = self.jobs[0]
        self.key = self.job['topic_key']
        self.job['scenes'][-1].update(kind='opinion', narration=VOICE)

    def approval(self, actor='CEO', key=None):
        self.path.write_text(json.dumps({'day': DAY, 'approved_by': actor, 'viewpoints':[
            {'topic_key':key or self.key,'narration':VOICE}]},ensure_ascii=False), encoding='utf-8')

    def test_exact_attribution_only_from_date_and_topic_record(self):
        self.job['approved_by']='CEO'
        self.assertFalse(ov.exact(self.job,ov.read(DAY)))
        self.approval('generator')
        self.assertFalse(ov.exact(self.job,ov.read(DAY)))
        self.approval(key=self.jobs[1]['topic_key'])
        self.assertFalse(ov.exact(self.job,ov.read(DAY)))
        self.approval()
        self.assertTrue(ov.exact(self.job,ov.read(DAY)))
        self.job['scenes'][-1]['narration']+=' 그리고 지원금을 받겠죠.'
        self.assertFalse(ov.exact(self.job,ov.read(DAY)))

    def test_public_boundary_rejects_before_network(self):
        with patch.object(c,'graphics_only_ojirap',return_value=False), \
             patch.object(c.urllib.request,'urlopen') as request:
            with self.assertRaisesRegex(ov.ViewpointPending,'no public Ojirap upload'):
                c.upload(self.root,self.job,'fixture')
            request.assert_not_called()

    def test_reviewed_batch_stops_before_render_or_upload_and_not_complete(self):
        ledger={'days':{DAY:{'status':'reviewed','jobs':self.jobs}},'publications':[]}
        with patch.object(c,'validate_batch'), patch.object(c,'journal_put') as save, \
             patch.object(c.media_renderer,'render') as render, patch.object(c,'upload') as upload:
            with self.assertRaisesRegex(ov.ViewpointPending,'owner_viewpoint_missing_or_changed'):
                c.publish_reviewed(ledger,'sha',DAY)
            save.assert_called_once()
            render.assert_not_called()
            upload.assert_not_called()
        self.assertEqual(ledger['days'][DAY]['status'],'owner_viewpoint_pending')

    def test_backup_reuses_pending_research_without_paid_calls(self):
        manifest={'stories':[{'topic_key':self.key}]}
        ledger={'days':{DAY:{'status':'owner_viewpoint_pending','viewpoint_research':{
            'manifest':manifest,'sha256':c.fingerprint(manifest)}}},'publications':[]}
        now=c.dt.datetime.fromisoformat(DAY+'T19:00:00+09:00')
        with patch.dict(c.os.environ,{'PUBLIC_UPLOADS_ENABLED':'true'}), patch.object(c.p,'now',return_value=now), \
             patch.object(c,'journal_get',return_value=(ledger,'sha')), patch.object(c,'preflight') as pre, \
             patch.object(c,'openai') as paid, patch.object(c,'journal_put') as save:
            with self.assertRaisesRegex(ov.ViewpointPending,'research already saved'):
                c.produce()
        pre.assert_not_called()
        paid.assert_not_called()
        save.assert_not_called()
