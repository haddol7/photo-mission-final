"""Veto a candidate hint when registered and observed surfaces visibly disagree."""
import cv2
import numpy as np


_srgb = np.arange(256, dtype=np.float64) / 255
_linear = np.where(_srgb <= .04045, _srgb / 12.92, ((_srgb + .055) / 1.055) ** 2.4)


def interior(mask):
    binary = (mask != 0).astype(np.uint8)
    _, _, width, height = cv2.boundingRect(binary)
    radius = max(1, round(min(width, height) * .025))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)
    return cv2.erode(binary, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0) != 0


def color_channels(bgr):
    hue, saturation, value = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV))
    reliable = (saturation >= 65) & (value >= 60) & (saturation.astype(float) * value / 255 >= 30)
    return hue // 5, saturation, value, reliable


class RegisteredSurface:
    """A repeated new marking is informative only under comparable illumination."""

    def __init__(self, target):
        occupied = np.zeros(36, dtype=bool)
        views = []
        for ref in getattr(target, 'reference_images', []):
            mask = interior(ref.mask)
            if mask.sum() < 64:
                continue
            image = ref.rgb[..., ::-1]
            hue, saturation, _, reliable = color_channels(image)
            hist = np.bincount(hue[mask & reliable], minlength=36)
            occupied |= hist >= max(5, mask.sum() * .002)
            views.append((image, mask, hue, saturation))
        self.known = np.logical_or.reduce([np.roll(occupied, k) for k in range(-2, 3)])
        levels = [self.shared_exposure(*v) for v in views]
        levels = [level for level in levels if level is not None and level > 0]
        self.exposure = (min(levels), max(levels)) if len(levels) >= 3 else None

    def shared_exposure(self, image, mask, hue, saturation):
        shared = mask & ((saturation < 65) | self.known[hue])
        if shared.sum() < max(192, mask.sum() * .4):
            return None
        return float(np.percentile(_linear[image[shared]] @ [.0722, .7152, .2126], 90))

    def novel_hue(self, image, mask, box):
        if not self.exposure or mask.shape != image.shape[:2]:
            return None
        hue, saturation, value, reliable = color_channels(image)
        level = self.shared_exposure(image, interior(mask), hue, saturation)
        if not level or abs(np.log2(level / np.clip(level, *self.exposure))) > .5:
            return None
        height, width = mask.shape
        x, y, r, b = np.rint(np.clip(box, 0., 1.) * [width, height, width, height]).astype(int)
        clipped = np.zeros_like(mask)
        clipped[y:b, x:r] = mask[y:b, x:r]
        region = interior(clipped)
        if region.sum() < 192 or (value[region] >= 60).mean() < .45:
            return None
        novel = (region & reliable & ~self.known[hue]).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(novel)
        if count < 2:
            return None
        component = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
        if .045 <= stats[component, cv2.CC_STAT_AREA] / region.sum() <= .36:
            return int(np.bincount(hue[labels == component], minlength=36).argmax())
        return None
