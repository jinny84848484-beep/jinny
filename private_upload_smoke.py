"""One explicitly dispatched channel-private synthetic transport probe. No ledger or generation provider."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode

import cloud_runner as oj
from world_kitchen import providers as wk

BRANCH = "shorts-private-smoke-20261205"
NAMES = {"ojirap", "kitchen"}

def require_context(channel):
    run = os.environ.get("GITHUB_RUN_ID", "")
    if (channel not in NAMES or os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch"
            or os.environ.get("GITHUB_RUN_ATTEMPT")!="1"
            or os.environ.get("GITHUB_REF")!="refs/heads/"+BRANCH
            or not re.fullmatch(r"[0-9]{1,22}",run)):
        raise RuntimeError("private fixture requires the approved first direct QA dispatch")
    return "[비공개 테스트] Shorts QA "+run+" "+channel

def refuse_if_already_present(token, channel_id, marker):
    qs=urlencode({"part":"contentDetails","mine":"true"})
    h={"Authorization":"Bearer "+token}
    rows=oj.http("https://www.googleapis.com/youtube/v3/channels?"+qs,headers=h)["items"]
    if len(rows)!=1 or rows[0]["id"]!=channel_id:raise RuntimeError("wrong owned channel")
    playlist=rows[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    q=urlencode({"part":"snippet","maxResults":50,"playlistId":playlist})
    rows=oj.http("https://www.googleapis.com/youtube/v3/playlistItems?"+q,headers=h)["items"]
    if any(row.get("snippet",{}).get("title")==marker for row in rows):
        raise RuntimeError("exact private QA marker already present; do not re-upload")

def run(channel):
    marker=require_context(channel)
    if channel=="ojirap":
        token=oj.youtube_token("ojirap")
        cid=oj.verify_channel("ojirap",token)
    else:
        token,_=wk.youtube_token()
        cid=wk.TEMPLATE["channel_id"]
    refuse_if_already_present(token,cid,marker)
    with tempfile.TemporaryDirectory(prefix="shorts-private-transport-") as tmp:
        folder=Path(tmp)
        path=folder/"short.mp4"
        subprocess.run(["ffmpeg","-nostdin","-v","error","-y","-f","lavfi","-i","testsrc2=size=360x640:rate=30",
                        "-t","4","-c:v","libx264","-pix_fmt","yuv420p","-movflags","+faststart",str(path)],check=True)
        print("Private test upload started on "+channel+"; exact Studio title: "+marker,flush=True)
        description="Private synthetic transport test. No public posting or scheduling. "+marker
        if channel=="ojirap":
            oj.p.write(folder/"upload-metadata.json",
                       {"title":marker,"description":description,"language":"ko"})
            vid=oj.upload(folder,{"channel":"ojirap","channel_id":cid,"category":"technology"},token,private_test=True)
        else:
            vid=wk.upload(path,{"title":marker,"description":description},token,None,private_test=True)
        print("Private fixture insert returned an ID; independent readback pending.",flush=True)
        for _ in range(18):
            try:
                item=oj.read_scheduled_video(vid,token,cid)
            except RuntimeError:
                time.sleep(5)
                continue
            status=item["status"]
            if (item["snippet"].get("title")!=marker or marker not in item["snippet"].get("description","")
                    or status.get("privacyStatus")!="private" or status.get("publishAt")):
                raise RuntimeError("private fixture metadata does not match; no repeat")
            value=status.get("uploadStatus")
            if value=="processed":
                print("Verified exact fixture on "+channel+": private, processed, and not scheduled.",flush=True)
                return
            if value not in {"uploaded","processing"}:
                raise RuntimeError("unexpected test processing status; inspect Studio, no repeat")
            time.sleep(5)
        raise RuntimeError("video processing not verified within 90 seconds; inspect Studio, no repeat")

if __name__=="__main__":
    try:
        if len(sys.argv)!=2:raise ValueError("select one allowed channel")
        run(sys.argv[1])
    except Exception as exc:
        # Do not publish IDs or provider response bodies in public Actions logs.
        print("Private fixture not fully verified. Inspect exact run marker in the authorized Studio; do not re-upload. "+type(exc).__name__,
              flush=True)
        sys.exit(1)
