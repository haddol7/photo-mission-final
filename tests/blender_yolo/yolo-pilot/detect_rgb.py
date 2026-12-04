"""Run in the existing Assessment 02 YOLO environment, outside the final app."""
import hashlib, json, os, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
audit = here.parent
root = audit.parent.parent
yolo = root/'common02/YOLOv5'
sys.path.insert(0, str(yolo))
os.environ.setdefault('YOLOv5_AUTOINSTALL','false')
import cv2, numpy as np, torch
from models.common import DetectMultiBackend
from utils.augmentations import letterbox
from utils.general import non_max_suppression, scale_boxes

def iou(a,b):
    inter=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    return inter/max(1e-9,(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-inter)

if __name__=='__main__':
    torch.set_num_threads(3)
    weights=yolo/'yolov5s.pt'
    dig=hashlib.sha256(weights.read_bytes()).hexdigest()
    assert dig=='8b3b748c1e592ddd8868022e8732fde20025197328490623cc16c6f24d0782ee'
    os.environ['TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD']='1'
    model=DetectMultiBackend(str(weights), device=torch.device('cpu'),data=str(yolo/'data/coco128.yaml'))
    output={'weights_sha256':dig,'frames':{}}
    for obj in ('CokeCan','iMacPro'):
        folder=audit/'clutter'/obj
        manifest=json.loads((folder/'solo.json').read_text())
        for query in manifest['targets'][0]['queries']:
            if not (query['id'].endswith('_surround') or query['id'].endswith('_target_at_side')):continue
            for f in query['frames']:
                path=folder/f['path'];key=f['sha256']
                assert hashlib.sha256(path.read_bytes()).hexdigest()==key
                if key in output['frames']:continue
                im=cv2.imread(str(path))
                h,w=im.shape[:2]; start=time.perf_counter()
                rgb=letterbox(im,640,stride=int(model.stride),auto=True)[0][:,:,::-1].transpose(2,0,1)
                tensor=torch.from_numpy(np.ascontiguousarray(rgb)).float().unsqueeze(0)/255.
                with torch.inference_mode(): boxes=non_max_suppression(model(tensor),0.25,0.45)[0]
                boxes=boxes.clone()
                boxes[:,:4]=scale_boxes(tensor.shape[2:],boxes[:,:4],im.shape)
                output['frames'][key]={'ms':round(1000*(time.perf_counter()-start),1),'dets':[
                    dict(cls=model.names[int(c)],conf=round(float(s),4),box=[x1/w,y1/h,x2/w,y2/h])
                    for x1,y1,x2,y2,s,c in boxes.tolist()]}
    (here/'detections.json').write_text(json.dumps(output))
    print(len(output['frames']),'rendered RGB frames processed')
