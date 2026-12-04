"""Local AKAZE-MLDB comparator with the same geometric acceptance policy."""

import math
from dataclasses import dataclass

import cv2
import numpy as np


DEFAULT_REGION = (0.20, 0.20, 0.60, 0.60)
RATIO = 0.75
DESCRIPTOR_BYTES = 61
ALGORITHM_AKAZE = "akaze-mldb"
ALGORITHM_SIFT = "sift"
MAX_REFERENCE_FEATURES = 380
MAX_REFERENCE_VIEWS = 9
ALIGNMENT_COVERAGE = 0.075
MAX_REQUIRED_MATCH_COVERAGE = 0.14


def parse_region(values):
    values = tuple(float(value) for value in values)
    if len(values) != 4 or not all(math.isfinite(value) for value in values):
        raise ValueError("Expected a finite x, y, w, h")
    x, y, width, height = values
    if x < 0 or y < 0 or width < 0.15 or height < 0.15:
        raise ValueError("Region is too small or outside the frame")
    if x + width > 1.0001 or y + height > 1.0001:
        raise ValueError("Region is outside the frame")
    return x, y, min(width, 1 - x), min(height, 1 - y)


@dataclass
class Features:
    points: np.ndarray
    descriptors: np.ndarray
    region: tuple[float, float, float, float]

    def inside(self, region, limit=MAX_REFERENCE_FEATURES):
        x, y, width, height = region
        points = self.points
        keep = (
            (points[:, 0] >= x) & (points[:, 0] <= x + width)
            & (points[:, 1] >= y) & (points[:, 1] <= y + height)
        )
        return Features(points[keep][:limit], self.descriptors[keep][:limit], region)

    @property
    def count(self):
        return len(self.points)


@dataclass
class Frame:
    image: np.ndarray
    gray: np.ndarray
    features: Features

    def quality(self, region):
        x, y, width, height = region
        rows, columns = self.gray.shape
        crop = self.gray[
            round(y * rows):round((y + height) * rows),
            round(x * columns):round((x + width) * columns),
        ]
        if crop.size == 0:
            return "target_lost"
        if np.mean(crop < 30) > 0.65:
            # A dark surface can occupy most pixels even in a correctly exposed
            # image. Use raw (not CLAHE-amplified) highlights and contrast to
            # distinguish it from an underexposed frame. Values are conservative
            # fractions of the 8-bit range: p90 >= 80 and p90-p10 >= 60.
            low, high = np.percentile(crop, (10, 90))
            if high < 80 or high - low < 60:
                return "too_dark"
        if cv2.Laplacian(crop, cv2.CV_32F).var() < 35:
            return "blur"
        selected = self.features.inside(region)
        if selected.count < 22 or coverage(selected.points, region) < 0.065:
            return "few_features"
        return "clear"

    def jpeg(self):
        success, content = cv2.imencode(".jpg", self.image, [cv2.IMWRITE_JPEG_QUALITY, 86])
        if not success:
            raise ValueError("Could not encode the evidence image")
        return content.tobytes()


class FeatureExtractor:
    def __init__(self, algorithm=ALGORITHM_AKAZE):
        if algorithm == ALGORITHM_AKAZE:
            self.detector = cv2.AKAZE_create(descriptor_type=cv2.AKAZE_DESCRIPTOR_MLDB, threshold=0.0008)
            self.descriptor_width = DESCRIPTOR_BYTES
            self.descriptor_dtype = np.uint8
        elif algorithm == ALGORITHM_SIFT:
            self.detector = cv2.SIFT_create(nfeatures=1100)
            self.descriptor_width = 128
            self.descriptor_dtype = np.float32
        else:
            raise ValueError("Unsupported feature algorithm")
        self.normalize = cv2.createCLAHE(clipLimit=2, tileGridSize=(8, 8))

    def describe(self, image):
        height, width = image.shape[:2]
        scale = min(1.0, 720 / max(height, width))
        if scale < 1:
            image = cv2.resize(
                image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA,
            )
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        keypoints, descriptors = self.detector.detectAndCompute(self.normalize.apply(gray), None)
        if descriptors is None:
            points = np.empty((0, 2), dtype=np.float32)
            descriptors = np.empty((0, self.descriptor_width), dtype=self.descriptor_dtype)
        else:
            order = sorted(range(len(keypoints)), key=lambda index: -keypoints[index].response)[:1100]
            height, width = gray.shape
            points = np.array(
                [(keypoints[index].pt[0] / width, keypoints[index].pt[1] / height) for index in order],
                dtype=np.float32,
            )
            descriptors = descriptors[order]
        features = Features(points, descriptors, (0.0, 0.0, 1.0, 1.0))
        return Frame(image, gray, features)


def coverage(points, region):
    if len(points) < 3:
        return 0.0
    return float(cv2.contourArea(cv2.convexHull(points)) / (region[2] * region[3]))


def supported_cells(points, region):
    origin = np.asarray(region[:2], dtype=np.float32)
    extent = np.asarray(region[2:], dtype=np.float32)
    cells = np.clip(((points - origin) / extent * 3).astype(int), 0, 2)
    counts = np.bincount(cells[:, 1] * 3 + cells[:, 0], minlength=9)
    return int(np.count_nonzero(counts >= 2))


def correspondences(reference, observed):
    if reference.count < 4 or observed.count < 4 or reference.descriptors.shape[1] != observed.descriptors.shape[1]:
        empty = np.empty((0, 2), dtype=np.float32)
        return empty, empty
    norm = cv2.NORM_L2 if reference.descriptors.shape[1] == 128 else cv2.NORM_HAMMING
    matcher = cv2.BFMatcher(norm)
    nearest = matcher.knnMatch(reference.descriptors, observed.descriptors, k=2)
    matches = sorted(
        (first for first, second in nearest if first.distance < RATIO * second.distance),
        key=lambda item: item.distance,
    )
    unique = {}
    for pair in matches:
        unique.setdefault(pair.trainIdx, pair.queryIdx)
    return reference.points[list(unique.values())], observed.points[list(unique)]


@dataclass
class Match:
    pairs: int = 0
    inliers: int = 0
    ratio: float = 0.0
    coverage: float = 0.0
    error: float = 1.0
    region: tuple[float, float, float, float] | None = None
    supported_cells: int = 0
    required_coverage: float = MAX_REQUIRED_MATCH_COVERAGE
    required_cells: int = 4
    matrix: np.ndarray | None = None

    @property
    def aligned(self):
        return (
            self.region is not None and self.inliers >= 12 and self.ratio >= 0.5
            and self.coverage >= ALIGNMENT_COVERAGE
            and self.error <= 0.007
        )

    @property
    def confirmed(self):
        return self.aligned and self.coverage >= self.required_coverage and self.supported_cells >= self.required_cells

    @property
    def score(self):
        return self.inliers * self.ratio * min(self.coverage, 0.4)


def project_region(region, matrix):
    x, y, width, height = region
    corners = np.array(
        [[x, y], [x + width, y], [x + width, y + height], [x, y + height]], np.float32,
    )
    projected = cv2.perspectiveTransform(corners.reshape(-1, 1, 2), matrix).reshape(-1, 2)
    if not np.isfinite(projected).all() or not cv2.isContourConvex(projected):
        return None
    area = cv2.contourArea(projected)
    if not 0.035 < area < 0.91 or not 0.20 < area / (width * height) < 4.5:
        return None
    if np.any(projected < -0.045) or np.any(projected > 1.045):
        return None
    low = np.maximum(np.min(projected, axis=0), 0)
    high = np.minimum(np.max(projected, axis=0), 1)
    return float(low[0]), float(low[1]), float(high[0] - low[0]), float(high[1] - low[1])


def compare(reference, observed):
    start, end = correspondences(reference, observed)
    if len(start) < 7:
        return Match(pairs=len(start))
    matrix, mask = cv2.findHomography(start, end, cv2.RANSAC, 0.008, maxIters=2000)
    if matrix is None or mask is None:
        return Match(pairs=len(start))
    inliers = mask.ravel().astype(bool)
    count = int(inliers.sum())
    if count < 4:
        return Match(pairs=len(start), inliers=count)
    supported = start[inliers]
    projected = cv2.perspectiveTransform(supported.reshape(-1, 1, 2), matrix).reshape(-1, 2)
    # A slim object may have usable features only across a narrow part of the framing box.
    reference_coverage = coverage(reference.points, reference.region)
    reference_cells = supported_cells(reference.points, reference.region)
    return Match(
        pairs=len(start), inliers=count, ratio=count / len(start),
        coverage=coverage(supported, reference.region),
        error=float(np.median(np.linalg.norm(projected - end[inliers], axis=1))),
        region=project_region(reference.region, matrix),
        supported_cells=supported_cells(supported, reference.region),
        required_coverage=max(ALIGNMENT_COVERAGE, min(MAX_REQUIRED_MATCH_COVERAGE, 0.36 * reference_coverage)),
        required_cells=min(4, max(3, math.ceil(0.66 * reference_cells))),
        matrix=matrix,
    )


def has_spatial_evidence(reference, observed):
    """Check for geometrically consistent tracks outside a single plane."""
    start, end = correspondences(reference, observed)
    if len(start) < 24:
        return False
    _, mask = cv2.findFundamentalMat(start, end, cv2.FM_RANSAC, 0.003, 0.995, 2500)
    if mask is None:
        return False
    tracks = mask.ravel().astype(bool)
    if tracks.sum() < 24 or tracks.mean() < 0.62:
        return False
    start, end = start[tracks], end[tracks]
    matrix, _ = cv2.findHomography(start, end, cv2.RANSAC, 0.007, maxIters=2500)
    if matrix is None:
        return False
    projected = cv2.perspectiveTransform(start.reshape(-1, 1, 2), matrix).reshape(-1, 2)
    off_plane = np.isfinite(projected).all(axis=1) & (
        np.linalg.norm(projected - end, axis=1) > 0.013
    )
    return bool(
        off_plane.sum() >= 8 and off_plane.mean() >= 0.20
        and coverage(start[off_plane], reference.region) >= 0.055
    )
