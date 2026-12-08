"""Foreground-only local features and object-relative geometry.

Masks are inferred from RGB by foreground.py. Renderer annotations must never
enter this module. Coordinates remain normalized in the original image.
"""

from dataclasses import dataclass
import cv2
import numpy as np

from matching import Features, Frame, Match, correspondences, coverage, supported_cells


def valid_object_region(values):
    values = tuple(float(value) for value in values)
    if (len(values) != 4 or not np.isfinite(values).all()
            or min(values[:2]) < 0 or min(values[2:]) < 0.002
            or values[0] + values[2] > 1.0001 or values[1] + values[3] > 1.0001):
        raise ValueError("Invalid object bounding box")
    return values


def has_close_detail(mask):
    """Require enough native pixels with an interior patch on the object."""
    interior = cv2.erode(mask, np.ones((11, 11), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
    return cv2.countNonZero(interior) >= 512


@dataclass
class ObjectFrame(Frame):
    mask: np.ndarray
    extra_features: Features | None = None

    def quality(self, region=None):
        values = self.gray[self.mask > 0]
        if len(values) < 64:
            return "target_lost"
        low, high = np.percentile(values, (10, 90))
        mostly_dark = np.mean(values < 30) > 0.65
        low_contrast = high - low < 60
        # Use original object pixels, not CLAHE or the enlarged detector crop.
        # Bright details on a dark surface remain valid; dim sensor noise and
        # underexposed texture must not become usable just by normalization.
        if (high < 35 or (mostly_dark and (high < 80 or low_contrast))
                or (high < 80 and low_contrast)):
            return "too_dark"
        # Ignore the silhouette edge and all background pixels when measuring
        # sharpness. That edge alone can be sharp on an otherwise blurred image.
        interior = cv2.erode((self.mask > 0).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        if np.count_nonzero(interior) < 64:
            return "few_features"
        if np.var(cv2.Laplacian(self.gray, cv2.CV_32F)[interior]) < 35:
            return "blur"
        if self.features.count < 12 or coverage(self.features.points, self.features.region) < 0.06:
            return "few_features"
        return "clear"


def describe_object(image, segmentation, limit=380, extra_limit=None):
    """Enlarge the RGB object crop before extraction, never the background."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    empty = Features(np.empty((0, 2), np.float32), np.empty((0, 128), np.float32), (0., 0., 1., 1.))
    mask = segmentation.mask
    if segmentation.bbox is None or not np.any(mask):
        return ObjectFrame(image, gray, empty, np.zeros(gray.shape, np.uint8))
    region = valid_object_region(segmentation.bbox)
    rows, cols = gray.shape
    xx, yy, ww, hh = region
    x0, y0 = max(0, int(xx * cols) - 5), max(0, int(yy * rows) - 5)
    x1, y1 = min(cols, int(np.ceil((xx + ww) * cols)) + 5), min(rows, int(np.ceil((yy + hh) * rows)) + 5)
    crop = gray[y0:y1, x0:x1].copy()
    raw_mask = mask[y0:y1, x0:x1]
    # Remove background before interpolation too; otherwise cubic filtering
    # mixes outside pixels into object-edge pixels before the later mask.
    crop[raw_mask == 0] = np.median(crop[raw_mask > 0]) if np.any(raw_mask) else 128
    scale = 512.0 / max(crop.shape)
    shape = (max(8, round(crop.shape[1] * scale)), max(8, round(crop.shape[0] * scale)))
    enlarged = cv2.resize(crop, shape, interpolation=cv2.INTER_CUBIC)
    local_mask = cv2.resize(raw_mask, shape, interpolation=cv2.INTER_NEAREST)
    # A margin inside the predicted silhouette excludes high-contrast floor/sky
    # edges that otherwise become accidental background fingerprints.
    local_mask = cv2.erode(local_mask, np.ones((3, 3), np.uint8))
    # The descriptor support extends beyond its center. Remove background RGB
    # before diffusion/CLAHE as well as masking keypoint centers afterwards.
    enlarged[local_mask == 0] = np.median(enlarged[local_mask > 0]) if np.any(local_mask) else 128
    normalized = cv2.createCLAHE(2.0, (8, 8)).apply(enlarged)
    detector = cv2.SIFT_create(nfeatures=1100,contrastThreshold=.025)
    keypoints, desc = detector.detectAndCompute(normalized, local_mask)
    if desc is None:
        features = Features(empty.points, empty.descriptors, region)
        return ObjectFrame(image, gray, features, mask, features if extra_limit is not None else None)
    ranked = sorted(range(len(keypoints)), key=lambda i: -keypoints[i].response)
    coords = np.asarray([((x0 + kp.pt[0] * crop.shape[1] / shape[0]) / cols,
                          (y0 + kp.pt[1] * crop.shape[0] / shape[1]) / rows)
                         for kp in keypoints])
    # Use the same cell quotas for both budgets, sharing one native SIFT pass.
    cells = np.clip((coords - (xx, yy)) / (ww, hh) * 3, 0, 2).astype(int)
    groups = [[] for _ in range(9)]
    for index in ranked:
        col, row = cells[index]
        groups[row * 3 + col].append(index)

    def select_features(budget):
        selected = {index for group in groups for index in group[:budget // 9]}
        for index in ranked:
            if len(selected) >= budget:
                break
            selected.add(index)
        order = [index for index in ranked if index in selected]
        points = coords[order].astype(np.float32)
        descriptors = desc[order].astype(np.float32)
        descriptors = np.sqrt(descriptors / np.maximum(descriptors.sum(axis=1,keepdims=True),1e-12)) * 255.
        # Quantize identically before and after artifact serialization.
        descriptors = np.rint(descriptors).clip(0,255).astype(np.float32)
        return Features(points, descriptors, region)

    features = select_features(limit)
    frame = ObjectFrame(image, gray, features, mask)
    if extra_limit is not None:
        # Preserve the coarse descriptor competition exactly. The richer view
        # is auxiliary evidence from the same RGB/mask, not a second capture.
        frame.extra_features = (features if features.count == len(ranked) and extra_limit >= len(ranked)
                                else select_features(extra_limit))
    return frame


def object_color_signature(image, segmentation):
    if segmentation.bbox is None:
        return np.zeros((10, 18), np.float32)
    x, y, w, h = segmentation.bbox
    rows, cols = image.shape[:2]
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    pixels = segmentation.mask > 0
    cells = [pixels]
    yy, xx = np.indices(pixels.shape)
    for row in range(3):
        for col in range(3):
            cells.append(pixels & (xx >= (x + col*w/3)*cols) & (xx < (x + (col+1)*w/3)*cols)
                         & (yy >= (y + row*h/3)*rows) & (yy < (y + (row+1)*h/3)*rows))
    return np.stack([hue_histogram(hsv, cell) for cell in cells])


def hue_histogram(hsv, cell):
    selected = cell & (hsv[..., 1] >= 65) & (hsv[..., 2] >= 32)
    if selected.sum() < max(8, cell.sum() * .01):
        return np.zeros(18, np.float32)
    hist = cv2.calcHist([hsv], [0], selected.astype(np.uint8), [18], [0, 180]).ravel()
    hist = .2*np.roll(hist, -1) + .6*hist + .2*np.roll(hist, 1)
    return (hist / hist.sum()).astype(np.float32)


def registered_surface_changed(reference, image, mask, matrix):
    """Check for a broad change of surface colour at corresponding foreground pixels."""
    height, width = image.shape[:2]
    rh, rw = map(int, reference.original_shape)
    x, y = map(int, reference.crop_box[:2])
    crop_to_unit = np.array([[1/rw, 0, x/rw], [0, 1/rh, y/rh], [0, 0, 1]])
    warp = np.diag([width, height, 1]) @ matrix @ crop_to_unit
    mapped = cv2.warpPerspective(reference.rgb, warp, (width, height))
    interior = cv2.warpPerspective(reference.mask, warp, (width, height), flags=cv2.INTER_NEAREST)
    valid = (cv2.erode(interior, np.ones((3, 3), np.uint8)) > 0) & (mask > 0)
    if valid.sum() < 256:
        return False
    ref = cv2.cvtColor(mapped[valid][:, None], cv2.COLOR_RGB2LAB)[:, 0].astype(np.float32)
    obs = cv2.cvtColor(image[valid][:, None], cv2.COLOR_BGR2LAB)[:, 0].astype(np.float32)
    # Exclude lightness: a darker copy of the same label should not trip
    # the removed-label check. Require a consistent shift over the object.
    delta = ref[:, 1:] - obs[:, 1:]
    shift = np.mean(delta > 18, axis=0) - np.mean(delta < -18, axis=0)
    return bool(np.max(np.abs(shift)) >= .25)


def dimmed_reference_histogram(reference, current_pixels):
    """Predict the enrolled hue histogram at the observed exposure."""
    rgb = reference.rgb[reference.mask > 0]
    source, observed = float(np.median(rgb)), float(np.median(current_pixels))
    if not (0 < observed < source - 30 and source < 255):
        return None
    gamma = np.log(observed / 255) / np.log(source / 255)
    if not 1 < gamma <= 4:
        return None
    lut = np.rint(255 * (np.arange(256) / 255) ** gamma).astype(np.uint8)
    hsv = cv2.cvtColor(cv2.LUT(rgb[:, None], lut), cv2.COLOR_RGB2HSV)
    return hue_histogram(hsv, np.ones(hsv.shape[:2], dtype=bool))


def mask_signature(segmentation):
    if segmentation.bbox is None:
        return np.zeros((32,32),np.uint8)
    rows, cols = segmentation.mask.shape
    x,y,w,h = segmentation.bbox
    crop = segmentation.mask[round(y*rows):round((y+h)*rows),round(x*cols):round((x+w)*cols)]
    return (cv2.resize(crop,(32,32),interpolation=cv2.INTER_NEAREST)>0).astype(np.uint8)


def silhouette_agreement(reference, silhouette, matrix, current_mask):
    """Overlap of the projected RGB-derived reference and current silhouettes."""
    rows,cols = current_mask.shape
    x,y,w,h = reference.region
    patch_to_reference = np.asarray([[w/32,0,x],[0,h/32,y],[0,0,1]],np.float64)
    pixels = np.diag([cols,rows,1.])
    projected = cv2.warpPerspective(silhouette,pixels @ matrix @ patch_to_reference,
                                    (cols,rows),flags=cv2.INTER_NEAREST)>0
    current = current_mask>0
    intersection = np.count_nonzero(projected & current)
    return min(intersection/max(1,projected.sum()),intersection/max(1,current.sum()))


def project_object_region(region, matrix):
    x, y, w, h = region
    corners = np.asarray([[x,y], [x+w,y], [x+w,y+h], [x,y+h]], np.float32)
    projected = cv2.perspectiveTransform(corners[:,None], matrix).reshape(-1,2)
    if not np.isfinite(projected).all() or not cv2.isContourConvex(projected):
        return None
    area = cv2.contourArea(projected)
    if not .12 < area / (w*h) < 8 or np.any(projected < -.05) or np.any(projected > 1.05):
        return None
    lo, hi = np.maximum(projected.min(0),0), np.minimum(projected.max(0),1)
    if min(hi-lo) < .002:
        return None
    return (*map(float, lo), *map(float, hi-lo))


def compare_object_plane(reference, observed, pairs=None):
    start, end = correspondences(reference, observed) if pairs is None else pairs
    if len(start) < 8:
        return Match(pairs=len(start))
    tolerance = max(.0015, min(.006, max(observed.region[2:]) * .014))
    matrix, mask = cv2.findHomography(start, end, cv2.RANSAC, tolerance, maxIters=2500)
    if matrix is None or mask is None:
        return Match(pairs=len(start))
    good = mask.ravel().astype(bool)
    if good.sum() < 4:
        return Match(pairs=len(start), inliers=int(good.sum()))
    predicted = cv2.perspectiveTransform(start[good,None], matrix).reshape(-1,2)
    return Match(pairs=len(start), inliers=int(good.sum()), ratio=float(good.mean()),
                 coverage=coverage(start[good], reference.region),
                 error=float(np.median(np.linalg.norm(predicted-end[good], axis=1))),
                 region=project_object_region(reference.region,matrix),
                 supported_cells=supported_cells(start[good],reference.region),
                 required_coverage=max(.075,min(.14,.36*coverage(reference.points,reference.region))),
                 required_cells=min(4,max(3,int(np.ceil(.66*supported_cells(reference.points,reference.region))))),
                 matrix=matrix)


def compare_objects(reference,observed):
    start,end = correspondences(reference,observed)
    plane = compare_object_plane(reference,observed,(start,end))
    if plane.confirmed:
        return plane
    if len(start)<20:
        return plane
    fundamental,mask = cv2.findFundamentalMat(start,end,cv2.FM_RANSAC,.0025,.995,3500)
    if fundamental is None or mask is None or mask.size!=len(start):
        return plane
    good = mask.ravel().astype(bool)
    source,target = start[good],end[good]
    if (good.sum()<20 or good.mean()<.65 or coverage(source,reference.region)<.20
            or supported_cells(source,reference.region)<4):
        return plane
    # Epipolar tracks can explain a real curved object when one homography
    # cannot. Affine projection here only predicts a conservative silhouette
    # envelope; identity support is measured with the epipolar-consistent tracks.
    affine,_ = cv2.estimateAffine2D(source,target,method=cv2.RANSAC,ransacReprojThreshold=.008,maxIters=2500)
    if affine is None:
        return plane
    matrix = np.vstack((affine,[0,0,1.]))
    region = project_object_region(reference.region,matrix)
    lines = np.column_stack((source,np.ones(len(source)))) @ fundamental.T
    error = np.abs(np.sum(lines*np.column_stack((target,np.ones(len(target)))),axis=1)) / np.maximum(np.linalg.norm(lines[:,:2],axis=1),1e-12)
    return Match(pairs=len(start),inliers=int(good.sum()),ratio=float(good.mean()),
                 coverage=coverage(source,reference.region),error=float(np.median(error)),
                 region=region,supported_cells=supported_cells(source,reference.region),
                 required_coverage=.20,required_cells=4,matrix=matrix)


def object_spatial_metrics(reference, observed):
    """Compare a single-plane explanation with epipolar-consistent object tracks.

This is a nonplanarity check, not a reconstructed mesh or an authenticity proof.
"""
    start, end = correspondences(reference, observed)
    result = {"pairs": len(start), "tracks": 0, "off_plane": 0, "off_fraction": 0., "spatial": False}
    if len(start) < 20:
        return result
    # Work in object-relative coordinates so small objects do not inherit a
    # whole-frame eight-pixel nonplanarity threshold.
    origin_a, origin_b = np.asarray(reference.region[:2]), np.asarray(observed.region[:2])
    scale_a, scale_b = max(reference.region[2:]), max(observed.region[2:])
    a = ((start-origin_a)/scale_a).astype(np.float32)
    b = ((end-origin_b)/scale_b).astype(np.float32)
    _, mask = cv2.findFundamentalMat(a,b,cv2.FM_RANSAC,.008,.995,3500)
    if mask is None or mask.size != len(a):
        return result
    good = mask.ravel().astype(bool)
    result["tracks"] = int(good.sum())
    if good.sum() < 20 or good.mean() < .65:
        return result
    a,b = a[good], b[good]
    matrix,_ = cv2.findHomography(a,b,cv2.RANSAC,.012,maxIters=3500)
    if matrix is None:
        return result
    projected = cv2.perspectiveTransform(a[:,None],matrix).reshape(-1,2)
    errors = np.linalg.norm(projected-b,axis=1)
    off = np.isfinite(errors) & (errors > .025)
    result.update(off_plane=int(off.sum()), off_fraction=float(off.mean()),
                  spatial=bool(off.sum() >= 7 and off.mean() >= .20
                               and coverage(a[off],(0.,0.,1.,1.)) >= .035))
    return result


def descriptor_plane_support(first, second):
    """Test whether a single plane already predicts widely distributed native features."""
    if first.extra_features is None or second.extra_features is None:
        return None
    a, b = correspondences(first.extra_features, second.extra_features)
    if len(a) < 40:
        return None
    a = a * np.asarray(first.gray.shape[::-1], dtype=np.float32)
    b = b * np.asarray(second.gray.shape[::-1], dtype=np.float32)
    plane, _ = cv2.findHomography(a, b, cv2.LMEDS)
    if plane is None or not np.isfinite(plane).all():
        return None
    predicted = cv2.perspectiveTransform(a[:, None], plane).reshape(-1, 2)
    errors = np.linalg.norm(predicted-b, axis=1)
    good = errors <= 1.5
    if good.mean() < .95 or np.percentile(errors, 90) > .8:
        return None
    for points, frame in ((a, first), (b, second)):
        _, _, w, h = cv2.boundingRect(frame.mask)
        hull = cv2.contourArea(cv2.convexHull(points[good]))
        if hull < .30 * w * h:
            return None
    return {'pairs': len(a), 'inlier_fraction': round(float(good.mean()), 3),
            'p90_pixels': round(float(np.percentile(errors, 90)), 3)}


def has_object_spatial_evidence(reference, observed):
    return object_spatial_metrics(reference, observed)["spatial"]
