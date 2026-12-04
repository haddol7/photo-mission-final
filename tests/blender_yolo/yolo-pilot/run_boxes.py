"""Detector-only audit; image path and hash are the sole fixture inputs to inference."""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch

from detect_rgb import audit, here, yolo
from models.common import DetectMultiBackend
from utils.augmentations import letterbox
from utils.general import non_max_suppression, scale_boxes

def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def predict(image, model):
    height, width = image.shape[:2]
    resized = letterbox(image, 640, stride=int(model.stride), auto=True)[0]
    rgb = np.ascontiguousarray(resized[:, :, ::-1].transpose(2, 0, 1))
    tensor = torch.from_numpy(rgb).float().unsqueeze(0) / 255
    with torch.inference_mode():
        boxes = non_max_suppression(model(tensor), .25, .45)[0]
        boxes[:, :4] = scale_boxes(tensor.shape[2:], boxes[:, :4], image.shape)
    return [dict(cls=model.names[int(c)], conf=round(float(conf), 4),
                 box=[x1 / width, y1 / height, x2 / width, y2 / height])
            for x1, y1, x2, y2, conf, c in boxes.tolist()]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--reuse', type=Path)
    parser.add_argument('manifests', type=Path, nargs='+')
    args = parser.parse_args()
    if args.out.exists(): sys.exit('Choose a new output to retain the previous run')
    torch.set_num_threads(3)
    weights = yolo / 'yolov5s.pt'
    digest = file_digest(weights)
    assert digest == '8b3b748c1e592ddd8868022e8732fde20025197328490623cc16c6f24d0782ee'
    os.environ['TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD'] = '1'
    model = DetectMultiBackend(str(weights), device=torch.device('cpu'), data=str(yolo/'data/coco128.yaml'))
    cache = {}
    if args.reuse:
        prior = json.loads(args.reuse.read_text())
        assert prior['weights_sha256'] == digest
        cache = prior['frames']
    results = {'weights_sha256': digest, 'params': {'confidence': .25, 'nms_iou': .45, 'size': 640,
              'threads': torch.get_num_threads(), 'device':'cpu'}, 'manifests':{}, 'frames':{}}
    reused = 0
    for path in args.manifests:
        manifest = json.loads(path.read_text())
        assert manifest['render_complete']
        results['manifests'][str(path.resolve().relative_to(audit))] = file_digest(path)
        for target in manifest['targets']:
            for frames in [target['registration'], *[q['frames'] for q in target['queries']]]:
                for frame in frames:
                    rgb_path = path.parent / frame['path']
                    key = frame['sha256']
                    assert file_digest(rgb_path) == key
                    if key in results['frames']: continue
                    if key in cache:
                        results['frames'][key] = cache[key]
                        reused += 1
                    else:
                        im = cv2.imread(str(rgb_path))
                        begin = time.perf_counter()
                        boxes = predict(im, model)
                        results['frames'][key] = {'ms':round(1000*(time.perf_counter()-begin),1),'dets':boxes}
        print(path, len(results['frames']), flush=True)
    results['reused'] = reused
    results['reuse_file'] = str(args.reuse) if args.reuse else None
    tmp = args.out.with_suffix('.tmp')
    tmp.write_text(json.dumps(results))
    tmp.replace(args.out)
if __name__ == '__main__': main()
