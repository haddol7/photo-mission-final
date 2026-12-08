"""Pinned official ALIKED/LightGlue inference, RGB object masks only."""
from dataclasses import dataclass
from pathlib import Path
from functools import wraps
from collections import OrderedDict
import hashlib,json,os,threading
import cv2,numpy as np,torch

HERE=Path(__file__).resolve().parent
from matching import Match,coverage,supported_cells
from object_matching import project_object_region

DEFAULT_RUNTIME=Path.home()/'.local/share/photo-mission/learned'
MODEL_HASHES={'aliked-n16.pth':'5be8704840ed662d9d8c561bf7279c222092674e7eb05fd0feab94899e9d82f2',
 'aliked_lightglue_v0-1_arxiv.pth':'d975e965b105311a6143194852297dff4f02aea5cc2e10cecfed966ca0e22503'}
_INFERENCE_LOCK=threading.RLock()
_MATCHER=None
_COMPACT_MATCHER=None
_RECOVERY_MATCHER=None


class LearnedRuntimeUnavailable(RuntimeError):
    """A missing or unverified optional inference runtime, not an inference failure."""

def serialized(function):
    @wraps(function)
    def run(*args,**kwargs):
        with _INFERENCE_LOCK:
            return function(*args,**kwargs)
    return run

def runtime_path():
    return Path(os.environ.get('PHOTO_MISSION_LEARNED_HOME',str(DEFAULT_RUNTIME)))

def model_provenance():
    import lightglue
    root=runtime_path()/'torchhub/checkpoints'
    source=Path(lightglue.__file__).parent
    tree=hashlib.sha256()
    for path in sorted(source.rglob('*.py')):
        tree.update(path.relative_to(source).as_posix().encode()+b'\0'+path.read_bytes()+b'\0')
    return {'source_commit':'5a650c444718caffc2669dc0094cde908f42dd73','runtime_network_calls':False,
            'source_path':str(source),'source_sha256':tree.hexdigest(),
            'checkpoints':{name:{'path':str(root/name),'sha256':hashlib.sha256((root/name).read_bytes()).hexdigest()}
                           for name in MODEL_HASHES}}

@dataclass
class Observation:
    features:dict
    original_points:np.ndarray
    bbox:tuple
    mask:np.ndarray
    image:np.ndarray

class LearnedMatcher:
    def __init__(self,feature='aliked',max_features=512,longside=768,detection_threshold=.2):
        if not 0 < detection_threshold <= 1:
            raise ValueError('Detection threshold must be in (0, 1]')
        torch.set_num_threads(4)
        if feature!='aliked':raise ValueError('Only the pinned ALIKED extractor is supported')
        self.feature,self.max_features,self.longside=feature,max_features,longside
        self.detection_threshold=float(detection_threshold)
        try:
            from lightglue import ALIKED,LightGlue
        except ImportError as error:
            raise LearnedRuntimeUnavailable('learned_package_unavailable') from error
        root=runtime_path()/'torchhub'
        for name,expected in MODEL_HASHES.items():
            path=root/'checkpoints'/name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
                raise LearnedRuntimeUnavailable('learned_checkpoint_unverified')
        if model_provenance()['source_sha256']!='8182c5cb46dd21e1e7c51cb789d77a5433c89f4d068d8b3eb4408d9fa0393771':
            raise LearnedRuntimeUnavailable('learned_source_unverified')
        torch.hub.set_dir(str(root))
        self.extractor=ALIKED(max_num_keypoints=max_features,detection_threshold=self.detection_threshold).eval().cpu()
        self.matcher=LightGlue(features=feature).eval().cpu()
        self.model_hashes=MODEL_HASHES
        cache=os.environ.get('PHOTO_MISSION_LEARNED_CACHE')
        self.cache=Path(cache) if cache else None
        if self.cache is not None:self.cache.mkdir(parents=True,exist_ok=True)
        self.feature_memory=OrderedDict()

    @torch.inference_mode()
    @serialized
    def extract(self,image,segmentation):
        h,w=image.shape[:2]
        if segmentation.bbox is None:
            return None
        key=hashlib.sha256(image.tobytes()+segmentation.mask.tobytes()+json.dumps(
            {'feature':self.feature,'max':self.max_features,'longside':self.longside,
             'detection_threshold':self.detection_threshold,'models':self.model_hashes,
             'implementation':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},sort_keys=True).encode()).hexdigest()
        if key in self.feature_memory:
            features,original=self.feature_memory.pop(key)
            self.feature_memory[key]=(features,original)
            return Observation(features,original,segmentation.bbox,segmentation.mask,image)
        path=self.cache/(key+'.npz') if self.cache is not None else None
        if path is not None and path.is_file():
            with np.load(path,allow_pickle=False) as f:
                features={k:torch.from_numpy(f[k]) for k in ('keypoints','keypoint_scores','descriptors','image_size')}
                original=f['original_points']
                self._remember(key,features,original)
                return Observation(features,original,segmentation.bbox,segmentation.mask,image)
        x,y,bw,bh=segmentation.bbox
        x0,y0=max(0,int(x*w)-5),max(0,int(y*h)-5)
        x1,y1=min(w,int(np.ceil((x+bw)*w))+5),min(h,int(np.ceil((y+bh)*h))+5)
        crop=image[y0:y1,x0:x1].copy()
        mask=segmentation.mask[y0:y1,x0:x1]
        neutral=np.median(crop[mask>0],axis=0).astype(np.uint8)
        crop[mask==0]=neutral
        scale=self.longside/max(crop.shape[:2])
        size=(max(16,round(crop.shape[1]*scale)),max(16,round(crop.shape[0]*scale)))
        crop=cv2.resize(crop,size,interpolation=cv2.INTER_CUBIC)
        local_mask=cv2.resize(mask,size,interpolation=cv2.INTER_NEAREST)
        local_mask=cv2.erode(local_mask,np.ones((3,3),np.uint8))
        crop[local_mask==0]=neutral
        tensor=torch.from_numpy(cv2.cvtColor(crop,cv2.COLOR_BGR2RGB).copy()).permute(2,0,1).float()/255
        features=self.extractor.extract(tensor,resize=None)
        points=features['keypoints'][0].cpu().numpy()
        ix=np.rint(points[:,0]).astype(int).clip(0,size[0]-1)
        iy=np.rint(points[:,1]).astype(int).clip(0,size[1]-1)
        keep=local_mask[iy,ix]>0
        for field in ('keypoints','keypoint_scores','descriptors'):
            features[field]=features[field][:,keep].contiguous().cpu()
        points=features['keypoints'][0].numpy()
        original=np.column_stack(((x0+(points[:,0]+.5)*(x1-x0)/size[0]-.5)/w,
                                  (y0+(points[:,1]+.5)*(y1-y0)/size[1]-.5)/h)).astype(np.float32)
        arrays={k:v.numpy() for k,v in features.items() if k in ('keypoints','keypoint_scores','descriptors','image_size')}
        arrays['original_points']=original
        if path is not None:np.savez_compressed(path,**arrays)
        self._remember(key,features,original)
        return Observation(features,original,segmentation.bbox,segmentation.mask,image)

    def _remember(self,key,features,original):
        self.feature_memory[key]=(features,original)
        while len(self.feature_memory)>96:self.feature_memory.popitem(last=False)

    @torch.inference_mode()
    @serialized
    def correspondences(self,first,second):
        empty=np.empty((0,2),np.float32)
        if first is None or second is None or len(first.original_points)<4 or len(second.original_points)<4:
            return empty,empty,np.empty(0,np.float32)
        output=self.matcher({'image0':first.features,'image1':second.features})
        pairs=output['matches'][0].cpu().numpy()
        scores=output['scores'][0].cpu().numpy()
        return first.original_points[pairs[:,0]],second.original_points[pairs[:,1]],scores

def get_matcher():
    global _MATCHER
    with _INFERENCE_LOCK:
        if _MATCHER is None:_MATCHER=LearnedMatcher(max_features=512,longside=768)
        return _MATCHER

def get_compact_matcher():
    """Resolve markings at a second image scale for small whole targets."""
    global _COMPACT_MATCHER
    with _INFERENCE_LOCK:
        if _COMPACT_MATCHER is None:
            _COMPACT_MATCHER = LearnedMatcher(longside=512, detection_threshold=.05)
        return _COMPACT_MATCHER


def get_recovery_matcher():
    """Propose weaker local features, retaining the independent acceptance gates.

    This is a bounded second pass after the ordinary identity bank fails. The
    RGB image, geometry, native-patch and pixel-motion checks are unchanged.
    """
    global _RECOVERY_MATCHER
    with _INFERENCE_LOCK:
        if _RECOVERY_MATCHER is None:
            _RECOVERY_MATCHER=LearnedMatcher(max_features=512,longside=768,detection_threshold=.01)
        return _RECOVERY_MATCHER

def geometric_metrics(first,second,start,end,scores):
    result={'pairs':len(start),'inliers':0,'coverage':0.,'score_mean':float(scores.mean()) if len(scores) else 0.}
    if len(start)<4:return result
    threshold=max(.0015,min(.006,max(second.bbox[2:])*.014))
    H,mask=cv2.findHomography(start,end,cv2.RANSAC,threshold,maxIters=3500)
    if H is None or mask is None:return result
    good=mask.ravel().astype(bool)
    hull=float(cv2.contourArea(cv2.convexHull(start[good]))) if good.sum()>=3 else 0.
    result.update(inliers=int(good.sum()),ratio=float(good.mean()),coverage=hull/(first.bbox[2]*first.bbox[3]),
                  median_error=float(np.median(np.linalg.norm(cv2.perspectiveTransform(start[good,None],H).reshape(-1,2)-end[good],axis=1))))
    return result


def affine_geometry(first, second, start, end):
    """Estimate a whole-object warp without extrapolating projective skew from a small patch."""
    if len(start) < 20:
        return Match(pairs=len(start))
    tolerance = max(.0015, min(.006, max(second.bbox[2:]) * .014))
    affine, mask = cv2.estimateAffine2D(start, end, method=cv2.RANSAC,
                                        ransacReprojThreshold=tolerance, maxIters=2500)
    if affine is None or mask is None:
        return Match(pairs=len(start))
    good = mask.ravel().astype(bool)
    if good.sum() < 20:
        return Match(pairs=len(start))
    matrix = np.vstack((affine, [0, 0, 1]))
    residual = cv2.transform(start[good, None], affine).reshape(-1, 2) - end[good]
    return Match(pairs=len(start), inliers=int(good.sum()), ratio=float(good.mean()),
                 coverage=coverage(start[good], first.bbox), supported_cells=supported_cells(start[good], first.bbox),
                 region=project_object_region(first.bbox, matrix), error=float(np.median(np.linalg.norm(residual, axis=1))),
                 matrix=matrix)


def geometry(first,second,start,end,scores):
    """Apply the existing foreground acceptance contract to learned pairs."""
    if len(start)<4:return Match(pairs=len(start))
    tolerance=max(.0015,min(.006,max(second.bbox[2:])*.014))
    H,mask=cv2.findHomography(start,end,cv2.RANSAC,tolerance,maxIters=3500)
    if H is None or mask is None:return Match(pairs=len(start))
    good=mask.ravel().astype(bool)
    if good.sum()<4:return Match(pairs=len(start),inliers=int(good.sum()))
    error=float(np.median(np.linalg.norm(cv2.perspectiveTransform(start[good,None],H).reshape(-1,2)-end[good],axis=1)))
    matched=Match(pairs=len(start),inliers=int(good.sum()),ratio=float(good.mean()),
        coverage=coverage(start[good],first.bbox),error=error,
        region=project_object_region(first.bbox,H),supported_cells=supported_cells(start[good],first.bbox),
        required_coverage=max(.075,min(.14,.36*coverage(first.original_points,first.bbox))),
        required_cells=min(4,max(3,int(np.ceil(.66*supported_cells(first.original_points,first.bbox))))),matrix=H)
    if matched.confirmed or len(start)<20:return matched
    F,fmask=cv2.findFundamentalMat(start,end,cv2.FM_RANSAC,.0025,.995,3500)
    if F is None or fmask is None:return matched
    good=fmask.ravel().astype(bool)
    a,b=start[good],end[good]
    if good.sum()<20 or good.mean()<.65 or coverage(a,first.bbox)<.2 or supported_cells(a,first.bbox)<4:return matched
    A,_=cv2.estimateAffine2D(a,b,method=cv2.RANSAC,ransacReprojThreshold=.008,maxIters=2500)
    if A is None:return matched
    H=np.vstack((A,[0,0,1.]))
    lines=np.column_stack((a,np.ones(len(a))))@F.T
    error=np.abs(np.sum(lines*np.column_stack((b,np.ones(len(b)))),axis=1))/np.maximum(np.linalg.norm(lines[:,:2],axis=1),1e-12)
    return Match(pairs=len(start),inliers=int(good.sum()),ratio=float(good.mean()),coverage=coverage(a,first.bbox),
        error=float(np.median(error)),region=project_object_region(first.bbox,H),supported_cells=supported_cells(a,first.bbox),
        required_coverage=.2,required_cells=4,matrix=H)
