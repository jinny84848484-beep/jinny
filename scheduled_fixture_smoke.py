"""Produce labeled fixture media with the real renderers, then verify+remove one real reservation."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlencode

from PIL import Image, ImageDraw
import cloud_runner as oj
import media_renderer
from world_kitchen import daily as kd, episode as ke, providers as kw

BASE = Path(__file__).resolve().parent
BRANCH = 'shorts-schedule-smoke-20261205'
CHANNELS = {'ojirap', 'kitchen'}
API = 'https://www.googleapis.com/youtube/v3/'
NOTICE = 'Synthetic QA-only fixture; never for public release.'

def command(*args):
    subprocess.run(args, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

def media(out, i):
    pic = Image.new('RGB', (560, 770), [(61, 89, 121), (75, 122, 94), (108, 89, 122), (91, 82, 67)][i % 4])
    draw = ImageDraw.Draw(pic)
    draw.rounded_rectangle((65, 160, 495, 610), 44, outline='white', width=6)
    draw.text((190, 368), f'QA FIXTURE {i+1}', fill='white')
    pic.save(out)

def tone(out, seconds):
    command('ffmpeg','-nostdin','-v','error','-y','-f','lavfi','-i',
            'sine=frequency=370:sample_rate=44100','-af','volume=0.04',
            '-t',str(seconds),str(out))

def oj_render(root, marker, day, cid):
    shutil.copyfile(BASE/'config.json',root/'config.json')
    checked = oj.p.now().isoformat()
    assets=root/'assets'; assets.mkdir()
    library={}
    for i in range(4):
        name=f'fixture-{i}'
        media(assets/(name+'.png'),i)
        library[name]={'path':f'assets/{name}.png','media_type':'image','notice':'테스트 이미지',
                       'credit':'QA fixture','source':'Local synthetic test asset'}
    oj.p.write(assets/'media-library.json',library)
    lines=['이 영상은 자동 제작과 예약을 확인하는 비공개 테스트입니다.',
           '화면과 소리는 유튜브 예약 확인을 위해 만든 시험 자료입니다.',
           '이 부분은 의견 검증 위치를 확인하는 테스트 문장입니다.',
           '검증이 끝나면 이 시험 영상만 지웁니다. 시청용 영상이 아닙니다.']
    topic='synthetic-fixture'
    job={'id':day+'-ojirap-qa-fixture','channel':'ojirap','channel_id':cid,'category':'technology',
         'editorial_status':'verified','verified_at':checked,'topic_key':topic,'title':marker,'description':NOTICE+'\n'+marker,
         'sources':[{'title':'Synthetic fixture only','url':url,'checked_at':checked} for url in
                    ('https://example.com/fixture','https://example.org/fixture')],
         'scenes':[{'kind':kind,'headline':'비공개 테스트','narration':line,'media':f'fixture-{i}',
                    'source_indices':[0,1] if kind=='fact' else []}
                    for i,(kind,line) in enumerate(zip(('hook','fact','opinion','closing'), lines))]}
    packet=root/'fixture.json'; oj.p.write(packet,job)
    # The fixture satisfies the existing exact-opinion file schema; it is not an
    # operational editorial directive and exists only inside the disposable directory.
    oj.p.write(root/'directives'/'ojirap'/'viewpoints'/(day+'.json'),
               {'day':day,'approved_by':'CEO','viewpoints':[{'topic_key':topic,'narration':lines[2]}]})
    def fixture_audio(j,folder,**_):
        spoken=oj.p.validate(j)
        step=16/len(spoken)
        tone(folder/'narration.mp3',16.35)
        return {'alignment':{'characters':list(spoken),'character_start_times_seconds':[i*step for i in range(len(spoken))],
                             'character_end_times_seconds':[(i+1)*step for i in range(len(spoken))]}}
    with patch.object(oj.p,'synthesize',side_effect=fixture_audio), patch.object(oj.p,'ffmpeg',return_value='/usr/bin/ffmpeg'):
        video=Path(media_renderer.render(packet)['path'])
    return video,job

def kitchen_render(root, marker, day):
    manifest=runpy.run_path(str(BASE/'tests'/'test_world_kitchen_daily.py'))['plan']()
    episode=ke.build_episode(manifest,day,root)
    episode['title']=marker
    episode['description']='AI 테스트 영상입니다. '+NOTICE+'\n'+marker
    for i, scene in enumerate(episode['scenes']):
        scene['title']='테스트용 화면'
        scene['footer']='QA 전용'
        scene['english']='Private pipeline test only.'
        if scene['kind']=='signature':
            media(scene['image'],i)
    def make_asset(prompt,path):
        media(path, len(list(root.glob('*.png'))) % 4)
    def fixture_voice(ep,folder):
        for scene in ep['scenes']:scene['duration']=2.5
        audio=folder/'qa-tone.wav'
        tone(audio,2.5*len(ep['scenes']))
        ep['narration_audio']=str(audio)
    with patch.object(kd,'openai_image',side_effect=make_asset),patch.object(kd,'narrate',side_effect=fixture_voice):
        return kd.render_reviewed(episode,root),episode

def read_items(token,video_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}',video_id):raise RuntimeError('unexpected YouTube identifier')
    return oj.http(API+'videos?'+urlencode({'id':video_id,'part':'snippet,status'}),
                   headers={'Authorization':'Bearer '+token})['items']

def reserve_and_remove(token,cid,marker,release,send,receipt,extra_verify):
    vid=None
    h={'Authorization':'Bearer '+token}
    try:
        vid=send()
        for _ in range(15):
            rows=read_items(token,vid)
            if not rows:
                time.sleep(4);continue
            item=rows[0]; meta=item.get('snippet',{}); status=item.get('status',{})
            if (len(rows)!=1 or item.get('id')!=vid or meta.get('title')!=marker
                    or meta.get('channelId')!=cid or marker not in meta.get('description','')
                    or status.get('privacyStatus')!='private'
                    or oj.read_youtube_time(status.get('publishAt'))!=release):
                raise RuntimeError('exact reservation metadata mismatch')
            if status.get('uploadStatus')=='processed':
                extra_verify(vid)
                print('Verified uploaded fixture, processed and private, reservation '+oj.youtube_time(release),flush=True)
                break
            if status.get('uploadStatus') not in {'uploaded','processing'}:
                raise RuntimeError('unexpected fixture processing state')
            time.sleep(4)
        else:raise RuntimeError('processing not yet verified')
    finally:
        # If the existing uploader received an ID but its verification threw, its
        # local receipt still lets us check the exact asset before any deletion.
        if vid is None and receipt.is_file():
            vid=json.loads(receipt.read_text())['video_id']
        if vid is not None:
            rows=read_items(token,vid)
            if len(rows)!=1:raise RuntimeError('use Studio to reconcile exact marker')
            row=rows[0]; s=row.get('snippet',{}); status=row.get('status',{})
            if not (row.get('id')==vid and s.get('channelId')==cid and s.get('title')==marker
                    and marker in s.get('description','') and status.get('privacyStatus')=='private'):
                raise RuntimeError('deletion identity guard blocked; use Studio for exact marker')
            oj.http(API+'videos?'+urlencode({'id':vid}),headers=h,method='DELETE')
            for _ in range(4):
                if not read_items(token,vid):
                    print('Deleted exact QA-only fixture and verified it is absent.',flush=True)
                    break
                time.sleep(2)
            else:raise RuntimeError('deletion not verified; use Studio')

def fail_if_marker_present(token,cid,marker):
    h={'Authorization':'Bearer '+token}
    channels=oj.http(API+'channels?part=contentDetails&mine=true',headers=h)['items']
    if len(channels)!=1 or channels[0]['id']!=cid:raise RuntimeError('wrong channel')
    playlist=channels[0]['contentDetails']['relatedPlaylists']['uploads']
    recent=oj.http(API+'playlistItems?'+urlencode({'part':'snippet','maxResults':50,'playlistId':playlist}),headers=h)['items']
    if any(x.get('snippet',{}).get('title')==marker for x in recent):raise RuntimeError('existing test; no repeat')

def main(channel,render_only):
    if channel not in CHANNELS:raise RuntimeError('invalid channel')
    run=os.environ.get('GITHUB_RUN_ID','')
    if not render_only and (os.environ.get('GITHUB_EVENT_NAME')!='workflow_dispatch'
            or os.environ.get('GITHUB_RUN_ATTEMPT')!='1' or os.environ.get('GITHUB_REF')!='refs/heads/'+BRANCH
            or not re.fullmatch(r'[1-9][0-9]{1,22}',run)):
        raise RuntimeError('requires exact first manual QA dispatch')
    now=dt.datetime.now(oj.SEOUL)
    day=(now.date()+dt.timedelta(days=1)).isoformat()
    release=dt.datetime.combine(dt.date.fromisoformat(day), dt.time(23, 58), tzinfo=oj.SEOUL)
    marker='[예약 테스트] Shorts QA '+(run if not render_only else 'local')+' '+channel
    cid=oj.p.cfg()['channels']['ojirap']['channel_id'] if channel=='ojirap' else kw.TEMPLATE['channel_id']
    with tempfile.TemporaryDirectory(prefix='shorts-schedule-fixture-') as td:
        root=Path(td)
        with patch.object(oj.p,'ROOT',root):
            if channel=='ojirap':
                video,job=oj_render(root,marker,day,cid)
            else:
                video,job=kitchen_render(root,marker,day)
            command('ffmpeg','-nostdin','-v','error','-i',str(video),'-f','null','-')
            print('Production renderer created a decodable synthetic fixture: '+channel,flush=True)
            if render_only:return
            if release-dt.datetime.now(oj.SEOUL)<dt.timedelta(hours=20):
                raise RuntimeError('safe deletion buffer not available; no upload')
            if channel=='ojirap':
                token=oj.youtube_token('ojirap');oj.verify_channel('ojirap',token)
                send=lambda:oj.upload(video.parent,job,token,publish_at=release)
                verify=lambda vid:None
            else:
                token,_=kw.youtube_token()
                send=lambda:kw.upload(video,job,token,release)
                verify=lambda vid:kw.verify_reservation(vid,token,marker,release)
            fail_if_marker_present(token,cid,marker)
            print('Reservation submission started; if needed find only exact Studio marker: '+marker,flush=True)
            reserve_and_remove(token,cid,marker,release,send,video.parent/'upload-receipt.json',verify)

if __name__=='__main__':
    try:main(sys.argv[1],'--render-only' in sys.argv[2:])
    except Exception as exc:
        # Do not leak private video IDs, provider details, paths, or credentials.
        if '--render-only' in sys.argv[2:]:raise
        print('QA not fully closed; do not replay. Reconcile only the exact QA marker in Studio. '+type(exc).__name__,flush=True)
        sys.exit(1)
