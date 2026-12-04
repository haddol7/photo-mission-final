"""Per-track constant integer translation without rescaling. No renderer metadata in the verifier."""
import hashlib,json,sys,types
from pathlib import Path

h=Path(__file__).resolve().parent
sys.path.insert(0,str(h.parent))
import replay as lab
import cv2
import numpy as np

class Shift:
    def __init__(self,target):
        self.engine=lab.capture.Verification(target)
        self.anchor=None
        self.original_mask=None
    def set_region(self,r):
        # Freeze the translation at track birth. Camera motion/parallax remains in the RGB.
        if self.anchor is None: self.anchor=r
    def observe(self,im,t):
        height,width=im.shape[:2]
        x,y,w,hh=self.anchor
        dx=round(width*(.5-x-w/2)); dy=round(height*(.5-y-hh/2))
        m=np.float32([[1,0,dx],[0,1,dy]])
        centered=cv2.warpAffine(im,m,(width,height),flags=cv2.INTER_NEAREST,borderMode=cv2.BORDER_CONSTANT,borderValue=(0,0,0))
        result=self.engine.observe(centered,t)
        bbox=getattr(lab.current_mask(self.engine),'bbox',None)
        self.original_mask=types.SimpleNamespace(bbox=None if bbox is None else (bbox[0]-dx/width,bbox[1]-dy/height,*bbox[2:]))
        return result
    def finish(self):return self.engine.finish()

def main():
    filename=sys.argv[1]
    raw=json.loads((h.parent/f'replay-{filename}.json').read_text())
    base=lab.audit/raw['manifest']; spec=json.loads(base.read_text())['targets'][0];base=base.parent
    bank=h.parent/'bank-CokeCan.npz'
    target=lab.capture.Target.decode(bank.read_bytes())
    detname='side-detections.json' if filename.startswith('side-') else 'detections-v2.json'
    det=json.loads((h.parent/detname).read_text())['frames']
    context=dict(lab.guided.__globals__,capture=types.SimpleNamespace(Verification=Shift),current_mask=lambda s:s.original_mask)
    guided=types.FunctionType(lab.guided.__code__,context)
    out=dict(name=filename,model=raw['model'],manifest=raw['manifest'], manifest_sha256=raw['manifest_sha256'],bank_sha256=lab.sha(bank),
             query_source=lab.sha(h.parent/f'replay-{filename}.json'),detections_sha256=lab.sha(h.parent/detname),script_sha256=lab.sha(Path(__file__)),queries={})
    for q in spec['queries']:
        frames=q['frames']
        assert all(lab.sha(base/f['path'])==f['sha256'] for f in frames)
        orig=raw['queries'][q['id']]
        row=guided(target,frames,base,det,orig['baseline'])
        out['queries'][q['id']]={'label':q['label'],'before':orig['yolo']['status'],'after':row}
        lab.save(h/f'center-{filename}.json',out)
        print(filename,q['id'],orig['yolo']['status'],row['status'],[sum(a['consistent'] for a in f['tracks']) for f in row['trace']],flush=True)
if __name__=='__main__':main()
