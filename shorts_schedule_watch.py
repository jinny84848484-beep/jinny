"""Read-only previous-day Shorts trigger diagnosis from a captured GitHub Actions listing."""
from __future__ import annotations
import argparse
import datetime as dt
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
CHANNELS = {
    "ojirap": ("Daily Shorts", ".github/workflows/shorts.yml",
               (dt.time(13,37), dt.time(16,17), dt.time(18,47), dt.time(20,17), dt.time(21,3)), "08:00", 2),
    "kitchen": ("World Kitchen daily", ".github/workflows/world-kitchen.yml",
                (dt.time(13,7), dt.time(16,7), dt.time(19,7), dt.time(21,7)), "19:00", 1),
}
ACTIVE = {"queued", "in_progress", "requested", "waiting", "pending"}

def instant(value):
    if not isinstance(value,str): raise ValueError("expected ISO-8601 timestamp")
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None: raise ValueError("timestamp needs an offset")
    return t.astimezone(KST)

def inspect(actions, now, target, *, grace=dt.timedelta(minutes=45)):
    # Set target explicitly for late checks; never silently move a dated recovery job overnight.
    if isinstance(target,str): target=dt.date.fromisoformat(target)
    if not isinstance(actions,dict) or not isinstance(actions.get("workflow_runs"),list):
        raise ValueError("missing workflow_runs list")
    at=instant(now) if isinstance(now,str) else now.astimezone(KST)
    production_day=target-dt.timedelta(days=1)
    day_start=dt.datetime.combine(production_day,dt.time.min,KST)
    runs=[]
    seen=set()
    for r in actions["workflow_runs"]:
        if not isinstance(r,dict) or type(r.get("id")) is not int or r["id"]<=0 or r["id"] in seen:
            raise ValueError("invalid or duplicated run identifier")
        seen.add(r["id"])
        born=instant(r.get("created_at"))
        if born>at: raise ValueError("snapshot contains a run after --as-of")
        runs.append((born,r))
    # A page containing only recent entries cannot justify concluding an earlier run was absent.
    covers_start=any(born<day_start for born,_ in runs)
    out={}
    for key,(name,path,slots,release,goal) in CHANNELS.items():
        first=dt.datetime.combine(production_day,slots[0],KST)
        last=dt.datetime.combine(production_day,slots[-1],KST)
        found=[]
        for born,r in runs:
            if not first<=born<day_start+dt.timedelta(days=1): continue
            if r.get("name")!=name or str(r.get("path","")).split("@",1)[0]!=path: continue
            if r.get("head_branch")!="main" or r.get("event")!="schedule": continue
            raw_started=r.get("run_started_at")
            started=instant(raw_started) if raw_started else None
            if started and (started<born or started>at): raise ValueError("invalid run start")
            found.append({"id":r["id"],"created":born.isoformat(),"started":started.isoformat() if started else None,
                          "status":r.get("status"),"conclusion":r.get("conclusion")})
        found.sort(key=lambda item:item["created"])
        if found:
            state="scheduled_run_active" if any(r["status"] in ACTIVE for r in found) else "scheduled_run_seen"
        elif at<first+grace: state="first_slot_grace"
        elif not covers_start: state="incomplete_snapshot"
        elif at<last+grace: state="not_observed_after_first_slot"
        else: state="not_observed_after_last_slot"
        out[key]={"state":state,"matches":found,"next_day_release_kst":release,"goal":goal,
                  "due_slots_kst":[s.strftime("%H:%M") for s in slots
                                    if dt.datetime.combine(production_day,s,KST)<=at]}
    return {"as_of":at.isoformat(),"requested_release_day":target.isoformat(),
            "production_day":production_day.isoformat(),"snapshot_covers_day_start":covers_start,
            "trigger_attribution":"candidate runs only; use github.event.schedule or job logs to bind an exact slot",
            "provider_and_youtube_verified":False,"channels":out}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs",type=Path,required=True)
    p.add_argument("--as-of",required=True)
    p.add_argument("--release-day",required=True)
    a=p.parse_args(argv)
    try:
        if a.runs.stat().st_size > 16_000_000: raise ValueError("snapshot too large")
        out=inspect(json.loads(a.runs.read_text()),a.as_of,a.release_day)
    except (OSError,TypeError,ValueError) as exc:
        print("schedule snapshot not verifiable:",exc,file=sys.stderr)
        return 2
    print(json.dumps(out,indent=2,ensure_ascii=False))
    return 0

if __name__=="__main__": sys.exit(main())
