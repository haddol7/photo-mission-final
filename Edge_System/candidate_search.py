"""Optional local YOLOv5 location proposals for live user-directed capture."""
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import threading

import cv2
import numpy as np

from candidate_recommendation import overlap
from foreground import DETECTED_FOREGROUND, segment, segment_detail
from matching import DEFAULT_REGION


MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_DIGEST = "1756087ed8297764c4b963771c8bc76f5c9c13f3f525ce8ee243e87eb9179e8d"
SNAPSHOT_TTL = 2.


class DetectorUnavailable(RuntimeError):
    pass


def letterbox(image):
    height, width = image.shape[:2]
    ratio = 640 / max(width, height)
    x, y = round(width * ratio), round(height * ratio)
    dw, dh = (640 - x) % 32 / 2, (640 - y) % 32 / 2
    scaled = cv2.resize(image, (x,y), interpolation=cv2.INTER_LINEAR) if (x,y)!=(width,height) else image
    return cv2.copyMakeBorder(scaled,round(dh-.1),round(dh+.1),round(dw-.1),round(dw+.1),
                              cv2.BORDER_CONSTANT,value=(114,114,114))


def same_extent(a,b):
    if overlap(a,b)<.85:
        return False
    return all(abs((a[k]+a[k+2])-(b[k]+b[k+2]))/2 <= .075 * min(a[k+2]-a[k],b[k+2]-b[k])
               for k in (0,1))


class CandidateDetector:
    def __init__(self, directory=MODEL_DIR):
        path=directory/'yolov5s-heads.onnx'
        self.meta=json.loads((directory/'yolov5s-heads.json').read_bytes())
        if self.meta['model_sha256']!=MODEL_DIGEST or hashlib.sha256(path.read_bytes()).hexdigest()!=MODEL_DIGEST:
            raise DetectorUnavailable('YOLOv5 candidate model checksum mismatch')
        self.net=cv2.dnn.readNetFromONNX(str(path))
        self.lock=threading.Lock()

    def detect(self, image):
        height,width=image.shape[:2]
        padded=letterbox(image)
        blob=cv2.dnn.blobFromImage(padded,1/255.,swapRB=True)
        with self.lock:
            self.net.setInput(blob)
            heads=self.net.forward(self.meta['outputs'])
        proposals=[]
        for head,stride,anchors in zip(heads,self.meta['strides'],self.meta['anchors']):
            _,_,h,w=head.shape
            data=head.reshape(3,85,h,w).transpose(0,2,3,1)
            # A product of two probabilities cannot exceed its objectness.
            ai,ys,xs=np.where(data[...,4] > np.log(.25/.75))
            if not len(ai):continue
            logits=data[ai,ys,xs]
            prob=1/(1+np.exp(-np.clip(logits,-80,80)))
            cls=np.argmax(prob[:,5:],axis=1)
            conf=prob[:,4]*prob[np.arange(len(cls)),cls+5]
            xy=(prob[:,:2]*2+np.stack((xs,ys),axis=1)-.5)*stride
            wh=(prob[:,2:4]*2)**2*np.asarray(anchors)[ai]
            for i in np.where(conf>.25)[0]:
                proposals.append((int(cls[i]),float(conf[i]),np.r_[xy[i]-wh[i]/2,wh[i]]))
        gain=min(padded.shape[0]/height,padded.shape[1]/width)
        offset=np.array([(padded.shape[1]-width*gain)/2,(padded.shape[0]-height*gain)/2])
        kept=[]
        for cls in {v[0] for v in proposals}:
            group=[v for v in proposals if v[0]==cls]
            indices=cv2.dnn.NMSBoxes([p[2].tolist() for p in group],[p[1] for p in group],.25,.45)
            for idx in np.asarray(indices,dtype=int).ravel():
                _,con,xywh=group[idx]
                a=(xywh[:2]-offset)/gain/[width,height]
                b=a+xywh[2:]/gain/[width,height]
                box=np.clip(np.r_[a,b],0.,1.).tolist()
                if min(box[2]-box[0],box[3]-box[1])>=.15:
                    kept.append(dict(box=box,label=self.meta['labels'][cls],confidence=round(con,4)))
        boxes=[]
        for row in sorted(kept,key=lambda d:-d['confidence']):
            if not any(same_extent(row['box'],d['box']) for d in boxes):
                boxes.append(dict(id=len(boxes)+1,**row,recommended=False))
            if len(boxes)>=12:break
        return boxes


@lru_cache(maxsize=1)
def load_detector():
    try:
        return CandidateDetector()
    except (OSError,ValueError,KeyError,cv2.error) as err:
        raise DetectorUnavailable("YOLOv5 candidate model unavailable") from err


def segment_aimed_candidate(image, region, prior=None, *, references=()):
    """Use a unique detection under the aiming point as a SAM box prompt."""
    # In the original camera orientation the stored shape is already a useful
    # point-prompt prior. Keep a full-looking mask, including thin protrusions
    # such as a straw that a category detector often leaves outside its box.
    observed = None
    height, width = image.shape[:2]
    if references and tuple(region) == DEFAULT_REGION:
        rh, rw = references[0].original_shape
        if (width >= height) == (rw >= rh):
            observed = segment(image, region, prior)
            if observed.valid:
                _, _, sw, sh = observed.bbox
                aspect = sw * width / (sh * height)
                for ref in references:
                    _, _, w, h = cv2.boundingRect(ref.mask)
                    if .75 <= aspect / (w / h) <= 1.33:
                        return observed
    try:
        boxes = load_detector().detect(image)
    except (DetectorUnavailable, cv2.error):
        boxes = []
    x, y, width, height = region
    cx, cy = x + width / 2, y + height / 2
    aimed = [row['box'] for row in boxes
             if row['box'][0] <= cx <= row['box'][2] and row['box'][1] <= cy <= row['box'][3]]
    if len(aimed) == 1 and (tuple(region) == DEFAULT_REGION or overlap((x,y,x+width,y+height),aimed[0]) >= .35):
        left, top, right, bottom = aimed[0]
        # A portrait reference box has different normalized proportions on a
        # landscape camera. The current detector supplies the whole extent.
        whole = segment_detail(image, (left, top, right-left, bottom-top), whole_candidate=True)
        if whole.valid:
            whole.method = DETECTED_FOREGROUND
            return whole
    return observed if observed is not None else segment(image, region, prior)


class SearchSnapshots:
    """Resolve a tap only while its detection remains fresh and unambiguous."""
    def __init__(self):
        self.frames={}

    def add(self,frame_id,timestamp,boxes):
        self.frames={k:v for k,v in self.frames.items() if timestamp-v[0]<SNAPSHOT_TTL}
        self.frames[frame_id]=(timestamp,boxes)

    def region(self,frame_id,candidate_id,now):
        if type(frame_id) is not int or type(candidate_id) is not int or frame_id not in self.frames:
            return None
        timestamp,boxes=self.frames[frame_id]
        if not 0<=now-timestamp<SNAPSHOT_TTL:
            return None
        current=next((b for b in boxes if b['id']==candidate_id),None)
        if current is None:return None
        box=current['box']
        previous=boxes
        for k,(_,rows) in self.frames.items():
            if k<=frame_id:continue
            peers=[b for b in rows if overlap(box,b['box'])>=.55]
            if len(peers)!=1:return None
            box=peers[0]['box']
            if sum(overlap(b['box'],box)>=.55 for b in previous)!=1:return None
            previous=rows
        return box[0],box[1],box[2]-box[0],box[3]-box[1]
