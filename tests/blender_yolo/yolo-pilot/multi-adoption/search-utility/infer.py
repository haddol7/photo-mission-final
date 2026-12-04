"""Run frozen YOLOv5 on hashes and RGB only; no fixture class or masks enter predict."""
import hashlib,json,os,sys,time
from pathlib import Path
import cv2
import torch


base=Path(__file__).resolve().parent
sys.path.insert(0,str(base.parents[1]))
from run_boxes import DetectMultiBackend,predict,yolo


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
manifest=base/'manifest.json'
source=json.loads(manifest.read_bytes())
assert source['render_complete']
target=source['targets'][0]
dest=base/'detections.json'
if dest.exists(): raise FileExistsError(dest)
weights=yolo/'yolov5s.pt'
assert sha(weights)=='8b3b748c1e592ddd8868022e8732fde20025197328490623cc16c6f24d0782ee'
os.environ['TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD']='1'
torch.set_num_threads(3)
model=DetectMultiBackend(str(weights),device=torch.device('cpu'),data=str(yolo/'data/coco128.yaml'))
cv2.setNumThreads(1)
def detect(f):
    path=base/f['path']
    assert sha(path)==f['sha256']
    image=cv2.imread(str(path))
    wall=time.perf_counter_ns()
    cpu=time.process_time_ns()
    dets=predict(image,model)
    return dict(dets=dets, ms=round((time.perf_counter_ns()-wall)/1e6,3),cpu_ms=round((time.process_time_ns()-cpu)/1e6,3))
warm=[]
for f in target['registration'][:2]:
    measurements=detect(f)
    warm.append(dict(sha256=f['sha256'],ms=measurements['ms'],cpu_ms=measurements['cpu_ms']))
frames={}
for frame in [*target['registration'],*[f for q in target['queries'] for f in q['frames']]]:
    if frame['sha256'] not in frames: frames[frame['sha256']]=detect(frame)
result=dict(weights_sha256=sha(weights),manifests={'yolo-pilot/multi-adoption/search-utility/manifest.json':sha(manifest)},
    params=dict(confidence=.25,nms_iou=.45,size=640,threads=3,device='cpu',cv2_threads=1),
    warmup=warm,reused=0,reuse_file=None,frames=frames,code_hashes={'infer.py':sha(Path(__file__)),'run_boxes.py':sha(base.parents[1]/'run_boxes.py')},
    timing_method='ms=monotonic wall time / cpu_ms=summed process CPU time, around in-memory pre-processing, network and NMS only, after 2 warm-up forwards using enrollment RGB; decode, checksums and JPEG/PNG I/O excluded.')
tmp=dest.with_suffix('.tmp')
tmp.write_text(json.dumps(result))
tmp.replace(dest)
print('YOLO complete',len(frames),'unique RGB images;',sum(len(r['dets']) for r in frames.values()),'detections',flush=True)
