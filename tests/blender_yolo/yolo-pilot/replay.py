"""Offline replay only. No engine inputs depend on query label, scene bounds or camera pose."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

here = Path(__file__).resolve().parent
audit = here.parent
root = audit.parents[1]
os.environ.setdefault("OMP_NUM_THREADS","2")
os.environ.setdefault("OPENBLAS_NUM_THREADS","1")
os.environ.setdefault("PHOTO_MISSION_SEGMENT_CACHE",str(audit/"foreground-cache"))
os.environ.setdefault("PHOTO_MISSION_LEARNED_CACHE",str(audit/"clutter/feature-cache"))
sys.path[:0] = [str(root/"final_project/Edge_System"),str(root/"final_project/tests")]
import cv2
import capture
from benchmark_rendered_scene import enroll, engine_source_hashes, image_at, observe_sequence

cv2.setNumThreads(1)
SEED = 5671
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def save(path,data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=1,allow_nan=False))
    temp.replace(path)

def iou(a,b):
    x,y=max(a[0],b[0]),max(a[1],b[1])
    intersection=max(0,min(a[2],b[2])-x)*max(0,min(a[3],b[3])-y)
    area=lambda k:max(0,k[2]-k[0])*max(0,k[3]-k[1])
    return intersection/max(1e-12,area(a)+area(b)-intersection)

def xywh(box):
    x,y,r,b=box
    return x,y,r-x,b-y

def boxed(region):
    x,y,w,h=region
    return x,y,x+w,y+h

def current_mask(verifier):
    # .segmentation holds the last MATCHED foreground prior, which can be stale.
    lane=getattr(verifier,"primary",verifier)
    return getattr(lane,"last_segmentation",None)

def tracked_candidates(detected,tracks):
    boxes=sorted((d for d in detected if min(xywh(d["box"])[2:])>=0.15),
                 key=lambda d:-d["conf"])[:3]
    pairs={}
    for i,d in enumerate(boxes):
        for tid,t in tracks.items():
            score=iou(d["box"],t["box"])
            if t["cls"]==d["cls"] and score>=0.35:
                pairs[i,tid]=score
    # Reuse an identity only on an unambiguous one-to-one continuation; otherwise
    # start fresh so conflicting detections cannot contribute previous evidence.
    matches={}
    for i,tid in pairs:
        if sum(p[0]==i for p in pairs)==1 and sum(p[1]==tid for p in pairs)==1:
            matches[i]=tid
    return boxes,matches

def same_trace(frames,trace):
    for f,t in zip(frames,trace,strict=True):
        assert f["path"]==t["path"]
        t["sha256"]=f["sha256"]
    return trace

def baseline(target,frames,base):
    cv2.setRNGSeed(SEED)
    verifier=capture.Verification(target)
    trace=same_trace(frames,observe_sequence(verifier,frames,base))
    out=verifier.finish()
    mask=current_mask(verifier)
    box=getattr(mask,"bbox",None)
    return {"status":out.status,"reason":out.reason,"trace":trace,
            "observed_box": [float(x) for x in boxed(box)] if box is not None else None}

def guided(target,frames,base,detections,control):
    cv2.setRNGSeed(SEED)
    tracks={}; uid=0; trace=[];any_box=False
    for f in frames:
        start=time.perf_counter()
        rgb=image_at(base,f)
        props=detections[f['sha256']]
        boxes,matches=tracked_candidates(props["dets"],tracks)
        any_box |= bool(boxes)
        updated={}; report=[]
        for i,d in enumerate(boxes):
            tid=matches.get(i)
            if tid is None:
                uid+=1;tid=uid
                track={"state":capture.Verification(target),"cls":d["cls"],"count":0}
                track["hint"]=d["box"]
                track["state"].set_region(xywh(d["box"]))
            else:
                track=tracks[tid]
                if iou(d["box"],track["hint"]) < 0.7:
                    track["state"].set_region(xywh(d["box"]))
                    track["hint"]=d["box"]
            track["box"]=d["box"]
            guide=track["state"].observe(rgb,float(f["timestamp"]))
            bbox=getattr(current_mask(track["state"]),"bbox",None)
            consistent=bbox is not None and iou(d["box"],boxed(bbox))>=0.30
            if consistent:
                track["count"]+=1
                updated[tid]=track
            report.append(dict(track=tid,cls=d["cls"],box=d["box"],conf=d["conf"],count=track["count"],
                               consistent=consistent,ready=bool(guide.ready and consistent),
                               direction=guide.direction,reason=guide.reason))
        tracks=updated
        ready=[a for a in report if a["ready"]]
        chosen=ready[0] if len(ready)==1 else (report[0] if len(report)==1 and report[0]["consistent"] else None)
        trace.append(dict(path=f["path"],sha256=f["sha256"],timestamp=f["timestamp"],
            tracks=report,chosen_track=chosen["track"] if chosen else None,ready=len(ready)==1,
            direction=chosen["direction"] if chosen else "closer",
            reason=chosen["reason"] if chosen else "비교할 후보를 한 개로 좁히도록 가까이 촬영하세요.",
            processing_ms=round((time.perf_counter()-start)*1000+props["ms"],3),detector_ms=props["ms"]))
    decisions=[]
    for tid,track in tracks.items():
        out=track["state"].finish()
        decisions.append(dict(track=tid,count=track["count"],cls=track["cls"],box=track["box"],status=out.status,reason=out.reason))
    approved=[d for d in decisions if d["count"]>=2 and d["status"]=="approved"]
    unresolved=[d for d in decisions if d["status"]=="review"]
    selected=None
    if not any_box:
        status=control["status"];reason="후보가 없어 기존 중앙 인증기를 적용했습니다. "+control["reason"]
        for item,c in zip(trace,control["trace"],strict=True):
            item.update(direction=c["direction"],ready=c["ready"],reason="중앙 대체: "+c["reason"],
                        processing_ms=round(c["processing_ms"]+item["processing_ms"],3))
    elif len(approved)==1 and not unresolved:
        selected=approved[0]["track"];status="approved";reason=approved[0]["reason"]
    elif len(decisions)==1 and not approved and decisions[0]["status"]!="approved":
        status=decisions[0]["status"];reason=decisions[0]["reason"]
    else:
        status="retry";reason="후보별 근거가 부족하거나 겹쳐 가까운 영상이 필요합니다."
    return dict(status=status,reason=reason,trace=trace,final_tracks=decisions,
                selected_track=selected,fallback=not any_box)

def evaluate_query(target,frames,base,detections):
    for f in frames:assert sha(base/f["path"])==f["sha256"]
    control=baseline(target,frames,base)
    return dict(baseline=control,yolo=guided(target,frames,base,detections,control))

def run(model):
    base=audit/"clutter"/model
    manifest=base/"solo.json"
    m=json.loads(manifest.read_text());spec=m["targets"][0]
    for f in spec['registration']: assert sha(base/f['path'])==f['sha256']
    target,reg=enroll(capture,spec,base,m["registration_roi"],SEED)
    same_trace(spec["registration"],reg["trace"])
    result=dict(model=model,manifest=str(manifest.relative_to(audit)),manifest_sha256=sha(manifest),
                registration=reg,queries={},engine_hashes=engine_source_hashes(root/"final_project/Edge_System"),
                experiment_sha256=sha(Path(__file__)),seed=SEED)
    if target:
        (here/f"bank-{model}.npz").write_bytes(target.encode())
    print(model,'host:',reg["status"],flush=True)
    controls={}
    for q in spec['queries']:
        for f in q['frames']: assert sha(base/f['path'])==f['sha256']
        if target:controls[q['id']]=baseline(target,q['frames'],base)
    detfile=here/"detections-v2.json"
    deadline=time.monotonic()+600
    while not detfile.is_file():
        if time.monotonic()>deadline:raise TimeoutError(detfile)
        time.sleep(2)
    result["detections_sha256"]=sha(detfile)
    detections=json.loads(detfile.read_text())["frames"]
    for q in spec['queries']:
        if target:
            control=controls[q['id']]
            yo=guided(target,q['frames'],base,detections,control)
        else:
            control=yo=dict(status="not_registered",reason=reg["reason"],trace=[])
        result["queries"][q["id"]]=dict(label=q["label"],baseline=control,yolo=yo,
            strict_identity_scored=not q["id"].endswith("_target_at_side"))
        print(model,q['id'],control["status"],yo["status"],flush=True)
    save(here/f"replay-{model}.json",result)

if __name__=="__main__":
    for model in sys.argv[1:]:run(model)
