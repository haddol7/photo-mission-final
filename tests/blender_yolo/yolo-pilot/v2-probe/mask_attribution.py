"""Offline positive-frame audit. Ground truth is read only after the capture calls."""
import json,types
from collections import defaultdict
from center_shift import Shift,h,lab

class RecordedShift(Shift):
    samples=None
    def observe(self, im, t):
        guide=super().observe(im,t)
        bounds=self.original_mask.bbox
        self.samples[t].append(None if bounds is None else [float(v) for v in lab.boxed(bounds)])
        return guide

def main():
    p=h.parent
    raw=json.loads((p/'replay-side-CokeCan.json').read_text())
    base=p/'side/CokeCan'
    spec=json.loads((base/'manifest.json').read_text())['targets'][0]
    bank=lab.capture.Target.decode((p/'bank-CokeCan.npz').read_bytes())
    det=json.loads((p/'side-detections.json').read_text())['frames']
    guided=types.FunctionType(lab.guided.__code__,dict(lab.guided.__globals__,capture=types.SimpleNamespace(Verification=RecordedShift),
        current_mask=lambda s:s.original_mask))
    output={}
    for q in spec['queries']:
        if q['label']!='same_instance':continue
        frames=q['frames']
        RecordedShift.samples=defaultdict(list)
        result=guided(bank,frames,base,det,raw['queries'][q['id']]['baseline'])
        row=[]
        for f,r in zip(frames,result['trace'],strict=True):
            b=f['target_bbox'];gt=[max(0,b['x'][0]),max(0,b['y_top'][0]),min(1,b['x'][1]),min(1,b['y_top'][1])]
            samples=RecordedShift.samples[f['timestamp']]
            assert len(samples)==len(r['tracks'])
            row.append([dict(track=track['track'],mask=box,mask_to_target_iou=round(lab.iou(box,gt),4) if box else 0,
                       proposal_to_target_iou=round(lab.iou(track['box'],gt),4),consistent=track['consistent'],ready=track['ready'])
                       for track,box in zip(r['tracks'],samples,strict=True)])
        output[q['id']]=dict(status=result['status'],frames=row)
    lab.save(h/'side-mask-attribution.json',output)
    for key,value in output.items():
        print(key,value['status'],[[x['mask_to_target_iou'] for x in f if x['proposal_to_target_iou']>=.5] for f in value['frames']])
if __name__=='__main__':main()
