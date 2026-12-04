"""Foreground optical-flow tracks and nonplanarity at pixel precision.

Only RGB and an RGB-derived object mask enter this check. Camera poses, depth
and renderer masks are never inputs. This does not prove capture authenticity.
"""
import cv2
import numpy as np


def dominant_plane(first,second):
    """Find the strongest plane for the explicitly selected robust profile.

    The classic path never calls this helper. The support threshold is .8px
    for every solver; a weak single fit must not manufacture off-plane motion.
    """
    if len(first)<4 or len(second)!=len(first):return None,'none',0
    candidates=[]
    def score(matrix):
        errors=np.linalg.norm(cv2.perspectiveTransform(first[:,None],matrix).reshape(-1,2)-second,axis=1)
        if not np.isfinite(errors).all():return None
        return int(np.count_nonzero(errors<=.8)),-float(np.median(errors))
    for name,method in (('ransac',cv2.RANSAC),('lmeds',cv2.LMEDS),('magsac',cv2.USAC_MAGSAC)):
        matrix,_=cv2.findHomography(first,second,method,.8,maxIters=3500,confidence=.995)
        if matrix is None or not np.isfinite(matrix).all():continue
        quality=score(matrix)
        if quality is None or quality[0]<4:continue
        candidates.append((quality,name,matrix))
        for _ in range(3):
            residuals=np.linalg.norm(cv2.perspectiveTransform(first[:,None],matrix).reshape(-1,2)-second,axis=1)
            valid=residuals<=.8
            if valid.sum()<4:break
            refined,_=cv2.findHomography(first[valid],second[valid],0)
            if refined is None or not np.isfinite(refined).all():break
            refined_quality=score(refined)
            if refined_quality is None or refined_quality<quality:break
            matrix,quality=refined,refined_quality
            candidates.append((quality,name+'-refined',matrix))
    if not candidates:return None,'none',0
    quality,name,matrix=max(candidates,key=lambda entry:entry[0])
    return matrix,name,quality[0]


def balanced_spatial_support(first, second, first_mask, second_mask, plane):
    """Measure off-plane motion without letting dense texture dominate the vote."""
    first_distance = cv2.distanceTransform(first_mask, cv2.DIST_L2, 3)
    second_distance = cv2.distanceTransform(second_mask, cv2.DIST_L2, 3)
    x0, y0 = np.rint(first).astype(int).T
    x1, y1 = np.rint(second).astype(int).T
    y1 = y1.clip(0, second_mask.shape[0] - 1)
    x1 = x1.clip(0, second_mask.shape[1] - 1)
    inner = (first_distance[y0, x0] >= 3) & (second_distance[y1, x1] >= 3)
    start, end = first[inner], second[inner]
    if len(start) < 60:
        return 0., 0, 0
    projected = cv2.perspectiveTransform(start[:, None], plane).reshape(-1, 2)
    residual = np.linalg.norm(projected - end, axis=1)
    outside = np.isfinite(residual) & (residual > 1.5)
    ys, xs = np.nonzero(first_mask)
    extent = np.array([xs.max() - xs.min() + 1, ys.max() - ys.min() + 1])
    cells = np.clip(((start - [xs.min(), ys.min()]) / extent * 6).astype(int), 0, 5)
    index = cells[:, 1] * 6 + cells[:, 0]
    totals = np.bincount(index, minlength=36)
    counts = np.bincount(index[outside], minlength=36)
    supported = totals >= 3
    if not supported.any():
        return 0., 0, 0
    fraction = float(np.mean(counts[supported] / totals[supported]))
    occupied = supported & (counts >= 2) & (counts >= .25 * totals)
    area = float(cv2.contourArea(cv2.convexHull(start[outside]))) / float(np.prod(extent)) if outside.sum() >= 3 else 0.
    return fraction, area, int(occupied.sum())


def _foreground_nonplanarity(first_image, first_mask, image, current_mask, solver=None,
                             check_sparse_motion=False, compact_tracks=False):
    result = {"spatial": False, "foreground_tracks": 0, "epipolar_tracks": 0,
              "off_plane": 0, "off_fraction": 0., "off_hull_fraction": 0.}
    if first_image.shape != image.shape or not np.any(first_mask) or not np.any(current_mask):
        return result
    height, width = image.shape[:2]
    raw0, raw1 = (cv2.cvtColor(item, cv2.COLOR_BGR2GRAY) for item in (first_image, image))
    # The flow and its feature detector must not read the original background.
    gray0, gray1 = raw0.copy(), raw1.copy()
    gray0[first_mask == 0] = np.median(gray0[first_mask > 0])
    gray1[current_mask == 0] = np.median(gray1[current_mask > 0])
    inside0 = cv2.erode(first_mask, np.ones((3, 3), np.uint8))
    inside1 = cv2.erode(current_mask, np.ones((3, 3), np.uint8))
    if compact_tracks:
        points = cv2.goodFeaturesToTrack(gray0, 600, .005, 2, mask=inside0, blockSize=3)
    else:
        points = cv2.goodFeaturesToTrack(gray0, 600, .008, 3, mask=inside0, blockSize=3)
    if points is None:
        return result
    window = (9, 9) if compact_tracks else (15, 15)
    options = dict(winSize=window, maxLevel=3,
                   criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, .01))
    following, status, _ = cv2.calcOpticalFlowPyrLK(gray0, gray1, points, None, **options)
    if following is None:
        return result
    reverse, backward, _ = cv2.calcOpticalFlowPyrLK(gray1, gray0, following, None, **options)
    if reverse is None:
        return result
    fb = np.linalg.norm(reverse - points, axis=2).ravel()
    good = status.ravel().astype(bool) & backward.ravel().astype(bool) & (fb < .6)
    a, b, fb = points.reshape(-1, 2)[good], following.reshape(-1, 2)[good], fb[good]
    valid = (b[:, 0] >= 0) & (b[:, 0] < width) & (b[:, 1] >= 0) & (b[:, 1] < height)
    a, b, fb = a[valid], b[valid], fb[valid]
    if len(a):
        ix = np.rint(b[:, 0]).astype(int).clip(0, width-1)
        iy = np.rint(b[:, 1]).astype(int).clip(0, height-1)
        valid = inside1[iy, ix] > 0
        a, b, fb = a[valid], b[valid], fb[valid]
    result["foreground_tracks"] = len(a)
    if len(a) < 20:
        return result
    fundamental, mask = cv2.findFundamentalMat(a, b, cv2.FM_RANSAC, .7, .995, 3500)
    if fundamental is None or mask is None or mask.size != len(a):
        return result
    good = mask.ravel().astype(bool)
    result.update(epipolar_tracks=int(good.sum()), epipolar_fraction=float(good.mean()),
                  forward_backward_error_p95=float(np.percentile(fb, 95)))
    if good.sum() < 20 or good.mean() < .7:
        return result
    a, b = a[good], b[good]
    if solver is None:
        # Preserve the V4 OpenCV call and RNG consumption for classic targets.
        matrix, _ = cv2.findHomography(a, b, cv2.RANSAC, .8, maxIters=3500)
    else:
        matrix, estimator, plane_inliers = solver(a, b)
    if matrix is None:
        return result
    errors = np.linalg.norm(cv2.perspectiveTransform(a[:, None], matrix).reshape(-1, 2) - b, axis=1)
    off = np.isfinite(errors) & (errors > 1.5)
    ys, xs = np.nonzero(first_mask)
    box_area = max(1, (xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1))
    area = float(cv2.contourArea(cv2.convexHull(a[off]))) / box_area if off.sum() >= 3 else 0.
    result.update(off_plane=int(off.sum()), off_fraction=float(off.mean()), off_hull_fraction=area,
                  homography_residual_quantiles_px={str(q): float(np.percentile(errors, q)) for q in (50, 75, 90, 95, 100)},
                  spatial=bool(off.sum() >= 8 and off.mean() >= .15 and area >= .06))
    if solver is not None:
        result.update(plane_estimator=estimator,plane_inliers=plane_inliers)
    if check_sparse_motion and not result['spatial'] and good.sum() >= 90 and good.mean() >= .8 and off.sum() >= 12:
        strongest, _, _ = dominant_plane(a, b)
        if strongest is not None:
            fraction, area, cells = balanced_spatial_support(a, b, first_mask, current_mask, strongest)
            # This is only support for one frame pair. The verifier must see it
            # in two successive intervals before treating it as depth evidence.
            result['distributed_motion'] = bool(fraction >= .04 and cells >= 3 and area >= .30)
    return result


def foreground_nonplanarity(first_image, first_mask, image, current_mask):
    """Classic V4 pixel tracking, thresholds and one-RANSAC RNG behavior."""
    return _foreground_nonplanarity(first_image,first_mask,image,current_mask,check_sparse_motion=True)


def foreground_nonplanarity_robust(first_image, first_mask, image, current_mask):
    """Same native tracks/thresholds with dominant-plane robust fitting."""
    return _foreground_nonplanarity(first_image,first_mask,image,current_mask,dominant_plane)


def foreground_nonplanarity_detail(first_image, first_mask, image, current_mask):
    """Try smaller native tracking windows on narrow, textured close-up parts."""
    original = foreground_nonplanarity_robust(first_image, first_mask, image, current_mask)
    if original['spatial'] or original['off_plane'] < 3:
        return original
    compact = _foreground_nonplanarity(first_image, first_mask, image, current_mask,
                                        dominant_plane, compact_tracks=True)
    if compact['spatial']:
        compact['track_window'] = 9
        return compact
    return original


# Common diagnostic-component interface; this implementation uses no background.
local_parallax = foreground_nonplanarity
