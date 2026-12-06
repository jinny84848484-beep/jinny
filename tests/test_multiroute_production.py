import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch

import cloud_runner as c
import pipeline as p
import relevant_media as m
from world_kitchen import daily as k


TOPIC = 'recipe-test-topic'
PHOTO = {'media_type': 'image'}
STOCK = {
    'topic_key': TOPIC, 'rights_reviewed': True, 'credit': 'Example / Pixabay',
    'source': 'https://pixabay.com/photos/lime-slice-1001/',
    'url': 'https://cdn.pixabay.com/photo/2020/01/01/10/10/lime-1001_1280.jpg',
    'sha256': hashlib.sha256(b'verified example').hexdigest(),
}
JOB = {'topic_key': TOPIC, 'channel': 'ojirap', 'visual_queries': ['direct subject', 'related subject']}


class Discovery(unittest.TestCase):
    def test_empty_feeds_are_advisory_only_when_hosted_runner_opts_in(self):
        with tempfile.TemporaryDirectory() as t, patch.object(p,'ROOT',Path(t)), patch.object(p,'STATE',Path(t)), patch.object(p,'news_candidates',return_value=([],[])), patch.object(p.urllib.request,'urlopen',side_effect=URLError('offline')):
            found=p.collect(allow_empty=True)
            self.assertEqual(found['topic_count'],0)
            self.assertEqual(p.read(found['path'])['news_article_candidates'],[])
            with self.assertRaisesRegex(RuntimeError, 'No trends'):
                p.collect()

    def test_first_route_outage_advances_to_related_and_curated(self):
        with patch.object(m,'search',side_effect=[URLError('offline'),{'backup':PHOTO}]), patch.object(m,'search_related_category',side_effect=TimeoutError), patch.dict(m.os.environ,{'OJIRAP_CURATED_STOCK_JSON':json.dumps([STOCK])}):
            candidates=m.candidates([JOB],diversify=True)
        self.assertEqual(len(candidates),2)
        self.assertTrue(candidates['backup']['illustrative_only'])
        asset=next(v for key,v in candidates.items() if key.startswith('pixabay-'))
        self.assertTrue(m.allowed_image(asset))
        self.assertFalse(asset['relevance_verified'])
        self.assertEqual(asset['notice'],'자료화면 · 실제 현장 아님')
        m.verify_image_bytes(asset,b'verified example')
        with self.assertRaisesRegex(ValueError,'no longer match'):
            m.verify_image_bytes(asset,b'changed at CDN')

    def test_prefetched_local_media_remains_offline(self):
        with tempfile.TemporaryDirectory() as t, patch.object(p,'ROOT',Path(t)), patch.object(c.urllib.request,'urlopen') as net:
            asset=Path(t)/'assets'/'legacy.png'
            asset.parent.mkdir()
            asset.write_bytes(b'local verified fixture')
            p.write(asset.parent/'media-library.json', {'legacy':{'path':'assets/legacy.png'}})
            c.download_media([{'scenes':[{'media':'legacy'}]}])
            net.assert_not_called()

    def test_catalog_rejects_unreviewed_unrelated_or_swapped_media(self):
        invalid=[
            {**STOCK,'rights_reviewed':False},
            {**STOCK,'topic_key':'wrong-topic'},
            {**STOCK,'url':STOCK['url'].replace('1001','1002')},
            {**STOCK,'url':STOCK['url'].replace('cdn.pixabay.com','cdn.pixabay.com.attacker.example')},
            {**STOCK,'source':'https://youtube.com/watch?v=fake'},
        ]
        with patch.dict(m.os.environ,{'OJIRAP_CURATED_STOCK_JSON':json.dumps(invalid)}):
            self.assertEqual(m.curated_pixabay(TOPIC,'ojirap'),{})


class Kitchen(unittest.TestCase):
    def test_unusable_completed_response_replans_once_and_reviews(self):
        with tempfile.TemporaryDirectory() as t, patch.object(k,'openai_text',side_effect=['no recipe', '{"dish":"new"}']) as ai, patch.object(k,'checked',return_value=({'dish':'new'},{'status':'PASS','issues':[] })) as review:
            track={}
            self.assertEqual(k.prepare('2026-12-08',{},[],Path(t),track),{'dish':'new'})
        self.assertEqual(ai.call_count,2)
        self.assertIs(ai.call_args.args[1],k.REPLAN_PROMPT)
        review.assert_called_once()
        self.assertEqual(track['dish'],'new')

    def test_quota_does_not_trigger_any_more_calls(self):
        with tempfile.TemporaryDirectory() as t, patch.object(k,'openai_text',side_effect=k.OpenAIQuotaDenied('quota')) as ai:
            with self.assertRaises(k.OpenAIQuotaDenied):
                k.prepare('2026-12-08',{},[],Path(t),{})
        ai.assert_called_once()

    def test_review_rejecting_source_replaces_dish_and_excludes_source(self):
        original={'dish':'old','sources':['https://source.example/old','https://second.example/old']}
        replacement={'dish':'new','sources':['https://source.example/new','https://second.example/new']}
        checks=[({}, {'status':'FAIL','issues':[{'code':'SOURCE_INACCESSIBLE'}]}),({'dish':'new'},{'status':'PASS','issues':[]})]
        with tempfile.TemporaryDirectory() as t, patch.object(k,'openai_text',side_effect=map(json.dumps,(original,replacement))) as ai, patch.object(k,'checked',side_effect=checks) as review:
            rejected=[]
            result=k.prepare('2026-12-08',{},rejected,Path(t),{})
        self.assertEqual(result,{'dish':'new'})
        self.assertEqual(rejected,['old'])
        self.assertIn('https://source.example/old',ai.call_args.args[0])
        self.assertEqual(review.call_count,2)
