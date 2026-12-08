"""Separate a user-selected foreground object before instance comparison.

Only RGB pixels and the user's framing region are inputs. The pretrained model
does not receive object classes, renderer masks/depth, fixture IDs or poses.
An empty result is an explicit capture failure; it never becomes the whole ROI.
The model is local to the Python Edge and makes no network/API calls at runtime.
"""

from dataclasses import dataclass
from functools import lru_cache
import os
import hashlib
import json
from pathlib import Path
import threading

import cv2
import numpy as np


@dataclass
class Segmentation:
    mask: np.ndarray
    bbox: tuple | None
    confidence: float
    method: str

    @property
    def foreground_bbox(self):
        return self.bbox

    @property
    def valid(self):
        return self.bbox is not None and self.confidence >= 0.5


_MODEL_LOCK = threading.RLock()
SEGMENTATION_VERSION = 'center-object-mask-v1'
DETAIL_SEGMENTATION_VERSION = 'user-roi-box-quality-search-v4'
DETECTED_FOREGROUND = 'detected_whole_object'
DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / '.local/final-3d-audit/mobile-sam/mobile_sam.pt'
EXPECTED_MODEL_SHA256 = '6dbb90523a35330fedd7f1d3dfc66f995213d81b29a5ca8108dbcdd4e37d6c2f'


@lru_cache(maxsize=1)
def model_provenance():
    path = Path(os.environ.get('PHOTO_MISSION_SEGMENT_MODEL', str(DEFAULT_MODEL_PATH)))
    return {'path':str(path), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
            'model':'MobileSAM vit_t', 'source':'https://github.com/ChaoningZhang/MobileSAM',
            'config_version':SEGMENTATION_VERSION,
            'default_policy':'classic',
            'policies':{'classic':SEGMENTATION_VERSION,'detail':DETAIL_SEGMENTATION_VERSION},
            'implementation_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'device':'cpu', 'runtime_network_calls':False}


def _empty(image, method):
    return Segmentation(np.zeros(image.shape[:2], np.uint8), None, 0.0, method)


def _region_pixels(region, shape):
    h, w = shape[:2]
    x, y, rw, rh = (float(v) for v in region)
    if not np.isfinite([x, y, rw, rh]).all() or rw <= 0 or rh <= 0:
        raise ValueError('A finite nonempty user framing region is required')
    return (max(0, int(x * w)), max(0, int(y * h)),
            min(w, int(np.ceil((x + rw) * w))), min(h, int(np.ceil((y + rh) * h))))


def _bbox(mask):
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    h, w = mask.shape
    return (float(xs.min() / w), float(ys.min() / h),
            float((xs.max() - xs.min() + 1) / w),
            float((ys.max() - ys.min() + 1) / h))


def _prior_bbox(prior):
    if isinstance(prior, Segmentation):
        return prior.bbox
    if isinstance(prior, np.ndarray):
        return _bbox(prior)
    if isinstance(prior, (tuple, list)) and len(prior) == 4:
        return tuple(prior)
    return None


def _prompts(region, shape, prior):
    """A small center search tolerates imprecise taps without an oracle box."""
    h, w = shape[:2]
    box = _prior_bbox(prior)
    x, y, rw, rh = region
    cx, cy = x + rw / 2, y + rh / 2
    # Initial framing is deliberately broad. Several independent central taps
    # cover a thin object without labeling background pixels as foreground.
    dx = min(0.01, rw * 0.075)
    dy = min(0.02, rh * 0.05)
    if box is None:
        values = [(cx,cy),(cx+2*dx,cy),(cx-2*dx,cy),(cx,cy-dy),(cx,cy+dy)]
    else:
        values = [(cx + offset * dx, cy) for offset in (0,1,-1,2,-2,3,-3,4,-4,5,-5,6,-6)]
        values += [(cx, cy - dy), (cx, cy + dy)]
        # A previous position is only a proposal. Keeping the framing-center
        # search as well allows actual camera motion between host captures.
        values.append((box[0]+box[2]/2,box[1]+box[3]/2))
    return np.array([[np.clip(px * w, 0, w - 1), np.clip(py * h, 0, h - 1)]
                     for px, py in values], dtype=np.float32)


def _component(mask, point):
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    x, y = np.rint(point).astype(int)
    x, y = np.clip(x, 0, mask.shape[1] - 1), np.clip(y, 0, mask.shape[0] - 1)
    label = int(labels[y, x])
    if label == 0 or n < 2:
        return None
    return labels == label


def _rank(mask, point, score, region, prior):
    mask = _component(mask, point)
    if mask is None:
        return None
    h, w = mask.shape
    x0, y0, x1, y1 = _region_pixels(region, mask.shape)
    area = int(mask.sum())
    roi_area = max(1, (x1 - x0) * (y1 - y0))
    # Planes covering the floor, building or entire framing window must not
    # stand in for an absent target. Do not clip a large background mask to ROI.
    inside = int(mask[y0:y1, x0:x1].sum())
    if area < max(30, int(h * w * 0.00015)) or area > roi_area * 0.72:
        return None
    if inside / area < 0.92:
        return None
    box = _bbox(mask)
    bx, by, bw, bh = box
    touches = sum((bx < region[0] + .005, by < region[1] + .005,
                   bx + bw > region[0] + region[2] - .005,
                   by + bh > region[1] + region[3] - .005))
    if touches >= 2 or area / max(1, bw * w * bh * h) < 0.12:
        return None
    if score < .55:
        return None
    # Prefer a complete object to a small texture patch within that object.
    # The area term is bounded and cannot turn a background plane valid.
    rank = float(score) + 0.09 * min(1.0, area / (roi_area * .2))
    old = _prior_bbox(prior)
    if old is not None:
        old_area = max(old[2] * old[3], 1e-8)
        ratio = bw * bh / old_area
        if ratio < .12 or ratio > 6:
            return None
        rank -= .035 * abs(np.log(max(ratio, 1e-8)))
        aspect_ratio = (bw / max(bh, 1e-8)) / (old[2] / max(old[3], 1e-8))
        if aspect_ratio < .25 or aspect_ratio > 4:
            return None
        rank -= .15 * abs(np.log(max(aspect_ratio, 1e-8)))
    return rank, Segmentation(mask.astype(np.uint8) * 255, box, float(np.clip(score, 0, 1)), 'mobile_sam')


@lru_cache(maxsize=1)
def _predictor():
    from mobile_sam import sam_model_registry, SamPredictor
    import torch

    checkpoint = Path(os.environ.get('PHOTO_MISSION_SEGMENT_MODEL', str(DEFAULT_MODEL_PATH)))
    if not checkpoint.is_file():
        raise RuntimeError('Local MobileSAM checkpoint is missing; configure PHOTO_MISSION_SEGMENT_MODEL')
    if hashlib.sha256(checkpoint.read_bytes()).hexdigest() != EXPECTED_MODEL_SHA256:
        raise RuntimeError('Local MobileSAM checkpoint hash does not match the verified official model')
    # A bounded CPU thread count keeps simultaneous video sessions responsive.
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    model = sam_model_registry['vit_t'](checkpoint=str(checkpoint))
    model.to(device='cpu')
    model.eval()
    return SamPredictor(model)


def prepare_segmenter():
    """Load and validate the shared CPU model before accepting a camera session."""
    if os.environ.get('PHOTO_MISSION_SEGMENTER') != 'grabcut':
        with _MODEL_LOCK:
            _predictor()


def _set_predictor_frame(predictor, image):
    """Under _MODEL_LOCK, reuse the encoder when a second prompt sees identical RGB."""
    key = (image.shape, image.dtype.str, hashlib.sha256(np.ascontiguousarray(image)).digest())
    if getattr(predictor, '_mission_frame_key', None) != key:
        predictor._mission_frame_key = None
        predictor.set_image(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        predictor._mission_frame_key = key


def segment(image, region, prior=None):
    """Return a full-resolution uint8 mask, normalized bbox and model confidence.

    ``prior`` may be the previous Segmentation, mask or normalized bbox. It is
    only a prompt hint, never a ground-truth identity/mask. Callers must decide
    object identity independently from foreground extraction.
    """
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3:
        raise ValueError('Expected a BGR image')
    region = tuple(float(v) for v in region)
    _region_pixels(region, image.shape)
    if os.environ.get('PHOTO_MISSION_SEGMENTER') == 'grabcut':
        return segment_grabcut(image, region, prior)
    cache_path = None
    cache_dir = os.environ.get('PHOTO_MISSION_SEGMENT_CACHE')
    if cache_dir:
        digest = hashlib.sha256(np.ascontiguousarray(image).tobytes())
        digest.update(json.dumps({'region':region, 'prior_bbox':_prior_bbox(prior),
            'model':model_provenance()}, sort_keys=True).encode('utf-8'))
        directory = Path(cache_dir)
        directory.mkdir(parents=True, exist_ok=True)
        cache_path = directory / (digest.hexdigest() + '.npz')
        if cache_path.is_file():
            with np.load(cache_path, allow_pickle=False) as data:
                mask = data['mask']
                if mask.dtype == np.uint8 and mask.shape == image.shape[:2]:
                    return Segmentation(mask, _bbox(mask), float(data['confidence']), 'mobile_sam')
    predictor = _predictor()
    prompts = _prompts(region, image.shape, prior)
    candidates = []
    with _MODEL_LOCK:
        _set_predictor_frame(predictor, image)
        for point in prompts:
            masks, scores, _ = predictor.predict(point_coords=point[None],
                point_labels=np.array([1]), multimask_output=True)
            for mask, score in zip(masks, scores):
                ranked = _rank(mask, point, float(score), region, prior)
                if ranked is not None:
                    candidates.append(ranked)
    result = max(candidates, key=lambda item: item[0])[1] if candidates else _empty(image, 'mobile_sam')
    if cache_path is not None:
        temporary = cache_path.with_suffix(f'.{os.getpid()}.tmp')
        with temporary.open('wb') as stream:
            np.savez_compressed(stream, mask=result.mask, confidence=np.float32(result.confidence))
        temporary.replace(cache_path)
    return result


def covers_candidate(segmentation, box):
    if not segmentation.valid:
        return False
    x, y, width, height = box
    sx, sy, sw, sh = segmentation.bbox
    horizontal = max(0, min(x+width, sx+sw)-max(x, sx))
    vertical = max(0, min(y+height, sy+sh)-max(y, sy))
    x0, y0, x1, y1 = _region_pixels(box, segmentation.mask.shape)
    within = np.count_nonzero(segmentation.mask[y0:y1, x0:x1])
    return (horizontal >= .72*width and vertical >= .78*height
            and within >= .42*(x1-x0)*(y1-y0)
            and within >= .83*np.count_nonzero(segmentation.mask))


def segment_detail(image, region, prior=None, *, whole_candidate=False):
    """Use the separately selected detail profile's ROI box/negative prompts.

    This does not replace the classic segment() path. Both profiles use the
    same RGB-only ranking policy, pretrained weights and foreground exclusions.
    A valid sharp central choice stays fixed; independent taps are searched
    only when that choice is empty or natively blurred.
    """
    if not isinstance(image,np.ndarray) or image.ndim!=3 or image.shape[2]!=3:
        raise ValueError('Expected a BGR image')
    region=tuple(float(v) for v in region)
    x0,y0,x1,y1=_region_pixels(region,image.shape)
    ranking_region = region
    if whole_candidate:
        x, y, width, height = region
        left, top = max(0, x-.20*width), max(0, y-.20*height)
        ranking_region = (left, top, min(1, x+1.20*width)-left, min(1, y+1.20*height)-top)
    if os.environ.get('PHOTO_MISSION_SEGMENTER')=='grabcut':
        result = segment_grabcut(image,ranking_region,prior)
        return result if not whole_candidate or covers_candidate(result,region) else _empty(image,'grabcut')
    path=None
    cache_dir=os.environ.get('PHOTO_MISSION_SEGMENT_CACHE')
    if cache_dir:
        key=hashlib.sha256(np.ascontiguousarray(image).tobytes())
        key.update(json.dumps({'region':region,'prior_bbox':_prior_bbox(prior),
                              'policy':DETAIL_SEGMENTATION_VERSION, 'whole_candidate':whole_candidate,
                              'model':model_provenance()},sort_keys=True).encode())
        directory=Path(cache_dir);directory.mkdir(parents=True,exist_ok=True)
        path=directory/(key.hexdigest()+'.npz')
        if path.is_file():
            with np.load(path,allow_pickle=False) as data:
                mask=data['mask']
                if mask.dtype==np.uint8 and mask.shape==image.shape[:2]:
                    return Segmentation(mask,_bbox(mask),float(data['confidence']),'mobile_sam_roi_box')
    rows,cols=image.shape[:2]
    x,y,rw,rh=region;cx,cy=x+rw/2,y+rh/2
    negatives=np.asarray(((cx,y+rh+.05),(cx,y-.05),
                          (x-.05,cy),(x+rw+.05,cy)),np.float32)
    negatives*=np.asarray((cols,rows),np.float32)
    negatives[:,0]=negatives[:,0].clip(0,cols-1)
    negatives[:,1]=negatives[:,1].clip(0,rows-1)
    predictor=_predictor();candidates=[]
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
    laplacian=cv2.Laplacian(gray,cv2.CV_32F)
    def sharp(candidate):
        interior=cv2.erode((candidate[1].mask>0).astype(np.uint8),np.ones((3,3),np.uint8))>0
        return np.count_nonzero(interior)>=64 and np.var(laplacian[interior])>=35
    with _MODEL_LOCK:
        _set_predictor_frame(predictor, image)
        def evaluate(positive):
            accepted_candidates=[]
            locations=np.vstack((positive,negatives))
            masks,scores,_=predictor.predict(point_coords=locations,point_labels=np.asarray([1,0,0,0,0]),
                box=np.asarray((x0,y0,x1,y1),np.float32),multimask_output=True)
            for mask,score in zip(masks,scores):
                accepted=_rank(mask,positive,float(score),ranking_region,prior)
                if accepted is not None and (not whole_candidate or covers_candidate(accepted[1],region)):
                    accepted_candidates.append(accepted)
            return accepted_candidates
        central=np.asarray((cx*cols,cy*rows),np.float32)
        primary=evaluate(central)
        preferred=max(primary,key=lambda item:item[0]) if primary else None
        if preferred is not None and sharp(preferred):
            candidates=[preferred]
        else:
            candidates=[item for item in primary if sharp(item)]
            prompts = _prompts(region,image.shape,prior)
            if whole_candidate:
                prompts = np.concatenate((prompts, np.asarray([
                    ((x+ux*rw)*cols, (y+uy*rh)*rows)
                    for ux,uy in ((.25,.5),(.75,.5),(.5,.25),(.5,.75))
                ], np.float32)))
            for positive in prompts:
                if np.allclose(positive,central):continue
                candidates.extend(item for item in evaluate(positive) if sharp(item))
    result=max(candidates,key=lambda item:item[0])[1] if candidates else _empty(image,'mobile_sam_roi_box')
    if path is not None:
        temporary=path.with_suffix(f'.{os.getpid()}.tmp')
        with temporary.open('wb') as stream:
            np.savez_compressed(stream,mask=result.mask,confidence=np.float32(result.confidence))
        temporary.replace(path)
    return result


def segment_grabcut(image, region, prior=None):
    """Deterministic, model-free comparison backend; not a fallback on failure."""
    h, w = image.shape[:2]
    x0, y0, x1, y1 = _region_pixels(region, image.shape)
    labels = np.zeros((h, w), np.uint8)
    rectangle = (x0, y0, x1 - x0, y1 - y0)
    background = np.zeros((1, 65), np.float64)
    foreground = np.zeros((1, 65), np.float64)
    cv2.setRNGSeed(5671)
    try:
        cv2.grabCut(image, labels, rectangle, background, foreground, 5, cv2.GC_INIT_WITH_RECT)
    except cv2.error:
        return _empty(image, 'grabcut')
    mask = (labels == cv2.GC_FGD) | (labels == cv2.GC_PR_FGD)
    candidates = []
    for point in _prompts(region, image.shape, prior):
        ranked = _rank(mask, point, .7, region, prior)
        if ranked is not None:
            candidates.append(ranked)
    if not candidates:
        return _empty(image, 'grabcut')
    result = max(candidates, key=lambda item:item[0])[1]
    result.method = 'grabcut'
    return result
