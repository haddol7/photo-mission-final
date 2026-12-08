"""Session state for target registration and multi-frame verification."""

from dataclasses import dataclass, field
from functools import partial
from io import BytesIO
import math
from zipfile import BadZipFile, ZipFile

import cv2
import numpy as np

from foreground import segment,segment_detail
from parallax import foreground_nonplanarity_detail, foreground_nonplanarity_robust
from object_matching import (valid_object_region, describe_object, compare_objects, object_color_signature, has_object_spatial_evidence, mask_signature, has_close_detail, silhouette_agreement)
from object_capture import ObjectVerification, RegistrationRequired
from registration_quality import appearance_stats, accepted as appearance_accepted
import reference_images as refcodec

try:
    # Bind the module while the benchmark's isolated aliases are active. The
    # verifier itself and its learned model are created only when requested.
    import fusion_capture as _fusion_capture
    import learned_identity as _learned_identity
except ModuleNotFoundError as error:
    if error.name != "fusion_capture":
        raise
    _fusion_capture = None

from matching import (
    ALGORITHM_AKAZE, ALGORITHM_SIFT, DEFAULT_REGION, DESCRIPTOR_BYTES, MAX_REFERENCE_FEATURES, MAX_REFERENCE_VIEWS,
    FeatureExtractor, Features, compare, has_spatial_evidence, parse_region,
    coverage, supported_cells,
)


MESSAGES = {
    "blur": "흔들리지 않게 잠시 멈춰 주세요.",
    "too_dark": "대상이 보이도록 밝은 곳에서 촬영해 주세요.",
    "few_features": "타겟의 글자나 무늬가 영역 안에 들어오게 해 주세요.",
    "target_lost": "처음 찍은 면의 무늬나 모서리가 다시 보이게 타겟를 화면에 맞춰 주세요.",
    "right": "타겟를 화면에 두고 오른쪽으로 조금 이동해 주세요.",
    "left": "타겟를 화면에 두고 왼쪽으로 조금 이동해 주세요.",
    "up": "타겟를 화면에 두고 카메라를 조금 올려 주세요.",
    "down": "타겟를 화면에 두고 카메라를 조금 내려 주세요.",
    "closer": "볼트나 접합부처럼 구별되는 부분을 사각형 안에 크게 담아 주세요.",
}
MAX_ARTIFACT_SIZE = 4_500_000
MAX_INFLATED_ARTIFACT_SIZE = 20_000_000
PREVIOUS_MAX_ARTIFACT_SIZE = 500_000
PREVIOUS_MAX_INFLATED_SIZE = 600_000
MIN_CAPTURE_SAMPLE_GAP = 0.20
MAX_CAPTURE_SAMPLE_GAP = 2.0
MAX_CONTINUITY_AGE = 1.0
COLOR_CONFLICT_THRESHOLD = 0.55


def validate_array_header(archive, member, current, descriptor_width=None):
    with archive.open(member) as stream:
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
        else:
            raise ValueError("Unsupported array encoding")
        name = member.filename.removesuffix(".npy")
        if name.startswith("points"):
            valid = len(shape) == 2 and 12 <= shape[0] <= MAX_REFERENCE_FEATURES and shape[1] == 2 and dtype == np.float32
        elif name.startswith("desc"):
            valid = len(shape) == 2 and 12 <= shape[0] <= MAX_REFERENCE_FEATURES and shape[1] == (descriptor_width or (DESCRIPTOR_BYTES if current else 128)) and dtype == np.uint8
        elif name.startswith("region"):
            valid = shape == (4,) and dtype == np.float32
        elif name.startswith("color"):
            valid = shape == (10, 18) and dtype == np.float32
        elif name.startswith("silhouette"):
            valid = shape == (32,32) and dtype == np.uint8
        else:
            valid = shape == ((3,) if name == "format" else (1,)) and dtype == np.uint8
        if not valid or stream.tell() + math.prod(shape) * dtype.itemsize != member.file_size:
            raise ValueError("Invalid target array header or length")


def validate_native_reference(reference,region,silhouette):
    refcodec.validate_reference(reference)
    if not np.allclose(reference.bbox,region,atol=1e-6,rtol=0):
        raise ValueError("Native reference mask and RootSIFT region do not agree")
    ys,xs=np.nonzero(reference.mask)
    native=(cv2.resize(reference.mask[ys.min():ys.max()+1,xs.min():xs.max()+1],
                       (32,32),interpolation=cv2.INTER_NEAREST)>0).astype(np.uint8)
    if (not isinstance(silhouette,np.ndarray) or silhouette.dtype!=np.uint8
            or silhouette.shape!=(32,32) or not np.array_equal(native,silhouette)):
        raise ValueError("Native reference and stored object silhouette do not agree")


@dataclass
class Target:
    views: list[Features]
    spatial: bool
    colors: list[np.ndarray] = field(default_factory=list)
    registration_revision: int = 1
    silhouettes: list[np.ndarray] = field(default_factory=list)
    reference_images: list[refcodec.ReferenceImage] = field(default_factory=list)

    @property
    def capture_profile(self):
        return {6:'framed-body-v6',5:'framed-detail-v5',4:'whole-object-v4',3:'foreground-v3'}.get(
            self.registration_revision,'legacy-reenrollment-required')

    @property
    def algorithm(self):
        return ALGORITHM_SIFT if self.views[0].descriptors.shape[1] == 128 else ALGORITHM_AKAZE

    def encode(self):
        if not 2 <= len(self.views) <= MAX_REFERENCE_VIEWS:
            raise ValueError("Unsupported registration view count")
        if self.registration_revision in (3,4,5,6) and self.algorithm != ALGORITHM_SIFT:
            raise ValueError("Foreground targets require RootSIFT descriptors")
        if self.algorithm == ALGORITHM_SIFT and self.registration_revision not in (1,3,4,5,6):
            raise ValueError("Earlier SIFT targets require their original schema")
        if self.registration_revision in (2,3,4,5,6) and len(self.views) < 5:
            raise ValueError("Multi-view targets require at least five views")
        if self.registration_revision == 1 and len(self.views) > 3:
            raise ValueError("Earlier targets support at most three views")
        width = 128 if self.algorithm == ALGORITHM_SIFT else DESCRIPTOR_BYTES
        if any(view.descriptors.shape != (view.count, width) for view in self.views):
            raise ValueError("Target views must use the same feature algorithm")
        arrays = {"spatial": np.array([int(self.spatial)], dtype=np.uint8)}
        if self.registration_revision in (4,5,6) and len(self.reference_images) != len(self.views):
            raise ValueError("Revision 4 requires a native foreground image per view")
        if self.registration_revision not in (4,5,6) and self.reference_images:
            raise ValueError("Previous formats cannot contain native reference images")
        modern = self.algorithm == ALGORITHM_AKAZE or self.registration_revision in (3,4,5,6)
        if modern:
            if len(self.colors) != len(self.views):
                raise ValueError("New targets require per-view color signatures")
            # Schema version, descriptor algorithm ID, decision-policy revision.
            if self.registration_revision not in (1, 2, 3, 4, 5, 6):
                raise ValueError("Unsupported registration revision")
            if self.registration_revision in (3,4,5,6) and len(self.silhouettes) != len(self.views):
                raise ValueError("Object targets require per-view silhouettes")
            arrays["format"] = np.array([1, 2 if self.algorithm == ALGORITHM_SIFT else 1, self.registration_revision], dtype=np.uint8)
        for index, view in enumerate(self.views):
            arrays[f"points{index}"] = view.points
            arrays[f"desc{index}"] = (
                np.clip(np.rint(view.descriptors), 0, 255).astype(np.uint8)
                if self.algorithm == ALGORITHM_SIFT else view.descriptors
            )
            arrays[f"region{index}"] = np.array(view.region, dtype=np.float32)
            if modern:
                arrays[f"color{index}"] = self.colors[index]
                if self.registration_revision in (3,4,5,6):
                    arrays[f"silhouette{index}"] = self.silhouettes[index]
                if self.registration_revision in (4,5,6):
                    reference = self.reference_images[index]
                    validate_native_reference(reference,view.region,self.silhouettes[index])
                    arrays.update(refcodec.reference_arrays(reference,index))
        output = BytesIO()
        np.savez_compressed(output, **arrays)
        content = output.getvalue()
        limit = MAX_ARTIFACT_SIZE if self.registration_revision in (4,5,6) else PREVIOUS_MAX_ARTIFACT_SIZE
        if len(content)>limit:
            raise ValueError("Target artifact exceeds its maximum size")
        return content

    @classmethod
    def decode(cls, content):
        if len(content) > MAX_ARTIFACT_SIZE:
            raise ValueError("Target artifact exceeds its maximum size")
        try:
            with ZipFile(BytesIO(content)) as archive:
                members = archive.infolist()
                inflated_size = sum(member.file_size for member in members)
                if inflated_size > MAX_INFLATED_ARTIFACT_SIZE:
                    raise ValueError("Target exceeds its uncompressed size limit")
                actual_names = {member.filename for member in members}
                current = "format.npy" in actual_names
                descriptor_width = DESCRIPTOR_BYTES if current else 128
                if current:
                    validate_array_header(archive,archive.getinfo("format.npy"),True)
                    with archive.open("format.npy") as source:
                        version_header = np.lib.format.read_array(source,allow_pickle=False)
                    if tuple(version_header) in ((1,2,3),(1,2,4),(1,2,5),(1,2,6)):
                        descriptor_width = 128
                native_format = "ref_shape0.npy" in actual_names
                declared_native = current and tuple(version_header) in ((1,2,4),(1,2,5),(1,2,6))
                if bool(declared_native) != native_format:
                    raise ValueError("Native reference arrays and policy revision do not agree")
                if not native_format and (len(content)>PREVIOUS_MAX_ARTIFACT_SIZE
                                           or inflated_size>PREVIOUS_MAX_INFLATED_SIZE):
                    raise ValueError("Previous target exceeds its original size limit")
                object_format = "silhouette0.npy" in actual_names
                count = (len(members) - (2 if current else 1)) // (9 if native_format else 5 if object_format else 4 if current else 3)
                if not 2 <= count <= MAX_REFERENCE_VIEWS:
                    raise ValueError("Unsupported registration view count")
                if native_format and (count<5 or not object_format):
                    raise ValueError("Revision 4 requires five object views and native references")
                names = {"spatial.npy"}
                if current:
                    names.add("format.npy")
                for index in range(count):
                    prefixes = ("points", "desc", "region", "color") if current else ("points", "desc", "region")
                    if object_format:
                        prefixes = (*prefixes,"silhouette")
                    names.update(f"{prefix}{index}.npy" for prefix in prefixes)
                    if native_format:
                        names.update(name+'.npy' for name in refcodec.reference_names(index))
                if len(members) != len(names) or actual_names != names:
                    raise ValueError("Unexpected target artifact structure")
                reference_names = {name+'.npy' for index in range(count) for name in refcodec.reference_names(index)} if native_format else set()
                for member in members:
                    if member.filename not in reference_names:
                        validate_array_header(archive, member, current,descriptor_width)
                if native_format:
                    for index in range(count):
                        refcodec.validate_reference_archive(archive,index)
            with np.load(BytesIO(content), allow_pickle=False) as arrays:
                if current:
                    version = arrays["format"]
                    if (version.dtype != np.uint8 or version.shape != (3,)
                            or tuple(version) not in ((1,1,1),(1,1,2),(1,2,3),(1,2,4),(1,2,5),(1,2,6))):
                        raise ValueError("Unsupported target format or algorithm")
                    if (int(version[2]) in (3,4,5,6)) != object_format:
                        raise ValueError("Target silhouettes and policy revision do not agree")
                    if int(version[2]) in (2,3,4,5,6) and count < 5:
                        raise ValueError("Multi-view targets require at least five views")
                    if int(version[2]) == 1 and count > 3:
                        raise ValueError("Earlier targets support at most three views")
                elif count > 3:
                    raise ValueError("Earlier targets support at most three views")
                spatial = arrays["spatial"]
                if spatial.shape != (1,) or spatial.dtype != np.uint8 or spatial[0] > 1:
                    raise ValueError("Invalid spatial flag")
                views = []
                colors = []
                silhouettes = []
                references = []
                for index in range(count):
                    points = arrays[f"points{index}"]
                    descriptors = arrays[f"desc{index}"]
                    if object_format:
                        region = valid_object_region(arrays[f"region{index}"])
                    else:
                        region = parse_region(arrays[f"region{index}"])
                    if (
                        points.ndim != 2 or points.shape[1] != 2
                        or not 12 <= len(points) <= MAX_REFERENCE_FEATURES
                        or descriptors.shape != (len(points), descriptor_width)
                        or descriptors.dtype != np.uint8
                        or points.dtype != np.float32 or not np.isfinite(points).all()
                        or np.any(points < 0) or np.any(points > 1)
                    ):
                        raise ValueError("Invalid target features")
                    views.append(Features(points,descriptors.astype(np.float32) if descriptor_width == 128 else descriptors,region))
                    if current:
                        color = arrays[f"color{index}"]
                        if (
                            color.shape != (10, 18) or color.dtype != np.float32 or not np.isfinite(color).all()
                            or np.any(color < 0) or np.any(color > 1)
                        ):
                            raise ValueError("Invalid color signature")
                        totals = color.sum(axis=1)
                        if not np.all(np.isclose(totals, 0.0, atol=1e-6) | np.isclose(totals, 1.0, atol=1e-4)):
                            raise ValueError("Invalid color histogram normalization")
                        colors.append(color)
                    if object_format:
                        silhouette = arrays[f"silhouette{index}"]
                        if silhouette.dtype != np.uint8 or silhouette.shape != (32,32) or np.any(silhouette>1) or not np.any(silhouette):
                            raise ValueError("Invalid object silhouette")
                        silhouettes.append(silhouette)
                    if native_format:
                        reference = refcodec.reference_from_arrays(arrays,index)
                        validate_native_reference(reference,region,silhouettes[index])
                        references.append(reference)
                return cls(views, bool(spatial[0]), colors, int(version[2]) if current else 1, silhouettes, references)
        except (BadZipFile, EOFError, KeyError, TypeError, OverflowError) as error:
            raise ValueError("Invalid target artifact") from error


@dataclass(frozen=True)
class Guide:
    direction: str
    reason: str
    ready: bool = False
    captured_views: int = 0
    required_views: int = 0
    object_region: tuple | None = None


@dataclass
class Outcome:
    status: str
    reason: str
    image: bytes | None = None
    target: bytes | None = None
    metrics: dict = field(default_factory=dict)


def center(region):
    x, y, width, height = region
    return np.array((x + width / 2, y + height / 2))


def move_direction(region):
    x, y, width, height = region
    margins = {"right": x, "left": 1 - x - width, "down": y, "up": 1 - y - height}
    return max(margins, key=lambda direction: round(margins[direction], 5))


def moved(region, observed, direction):
    offset = center(observed) - center(region)
    axis, sign = {"left": (0, 1), "right": (0, -1), "up": (1, 1), "down": (1, -1)}[direction]
    return float(offset[axis] * sign) >= 0.048


def appearance_signature(gray, region):
    x, y, width, height = region
    rows, columns = gray.shape
    crop = gray[round(y * rows):round((y + height) * rows), round(x * columns):round((x + width) * columns)]
    signature = cv2.resize(crop, (24, 24), interpolation=cv2.INTER_AREA).astype(np.float32)
    return signature - signature.mean()


def hue_histogram(crop):
    if not crop.size:
        return np.zeros(18, dtype=np.float32)
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = ((hsv[..., 1] >= 65) & (hsv[..., 2] >= 32)).astype(np.uint8)
    if mask.sum() < max(24, mask.size * 0.01):
        return np.zeros(18, dtype=np.float32)
    hist = cv2.calcHist([hsv], [0], mask, [18], [0, 180]).reshape(-1)
    hist = 0.2 * np.roll(hist, -1) + 0.6 * hist + 0.2 * np.roll(hist, 1)
    return (hist / hist.sum()).astype(np.float32)


def color_signature(image, region):
    x, y, width, height = region
    rows, columns = image.shape[:2]
    crop = image[round(y * rows):round((y + height) * rows), round(x * columns):round((x + width) * columns)]
    if not crop.size:
        return np.zeros((10, 18), dtype=np.float32)
    cells = [hue_histogram(crop)]
    cell_rows = np.linspace(0, crop.shape[0], 4).astype(int)
    cell_cols = np.linspace(0, crop.shape[1], 4).astype(int)
    for row in range(3):
        for col in range(3):
            cells.append(hue_histogram(crop[cell_rows[row]:cell_rows[row+1], cell_cols[col]:cell_cols[col+1]]))
    return np.stack(cells)


def aligned_color_signature(image, reference_region, reference_to_observed):
    x, y, width, height = reference_region
    rows, columns = image.shape[:2]
    normalized_pixels = np.diag([1.0 / columns, 1.0 / rows, 1.0])
    reference_crop = np.array([[96.0 / width, 0, -96.0 * x / width],
                               [0, 96.0 / height, -96.0 * y / height], [0, 0, 1]])
    try:
        observed_to_crop = reference_crop @ np.linalg.inv(reference_to_observed) @ normalized_pixels
    except np.linalg.LinAlgError:
        return np.zeros((10, 18), dtype=np.float32)
    aligned = cv2.warpPerspective(image, observed_to_crop, (96, 96), flags=cv2.INTER_LINEAR)
    return color_signature(aligned, (0, 0, 1, 1))


def color_conflict(reference, observed):
    conflicts = [
        ref.sum() >= 0.9 and current.sum() >= 0.9
        and cv2.compareHist(ref, current, cv2.HISTCMP_BHATTACHARYYA) > COLOR_CONFLICT_THRESHOLD
        for ref, current in zip(reference, observed, strict=True)
    ]
    return conflicts[0] or sum(conflicts[1:]) >= 2


def distinct_observation(first, current, first_image, current_image):
    movement = max(abs(a - b) for a, b in zip(first, current, strict=True))
    appearance_change = float(np.mean(np.abs(first_image - current_image)))
    return movement >= 0.008 or appearance_change >= 1.8


class ClassicalRegistration:
    """Collect object-only references without mistaking arrow cues for poses.

    Five quality observations must have different similarity-normalized image
    geometry. A left/right/top/bottom sign computed from a homography is only
    an optional guide cue; it is not an estimate of the camera's 3D pose.
    """
    REQUIRED_VIEWS = 5
    DIRECTIONS = ("right", "left", "up", "down")
    MIN_VIEW_CHANGE = 0.006
    MIN_AXIS_CUE = 0.025
    requires_close_detail = False

    def __init__(self):
        self.segment = segment
        self.describe_object = describe_object
        self.compare_objects = compare_objects
        self.object_color_signature = object_color_signature
        self.object_spatial_evidence = has_object_spatial_evidence
        self.mask_signature = mask_signature
        self.extractor = FeatureExtractor()
        self.set_region(DEFAULT_REGION)

    def set_region(self, region):
        if hasattr(self, "region") and self.region == region:
            return
        self.region = region
        self.view = None
        self.image = None
        self.ready_target = None
        self.direction = self.DIRECTIONS[0]
        self.views = []
        self.colors = []
        self.transforms = []
        self.view_signatures = []
        self.last_accepted_at = None
        self.anchor_provider = None
        self.horizontal_views = 0
        self.vertical_views = 0
        self.horizontal_signs = set()
        self.vertical_signs = set()
        self.segmentation = None
        self.first_mask = None
        self.first_rgb = None
        self.segment_confidences = []
        self.observed_region = None
        self.registration_quality_issue = None
        self.masks = []
        self.reference_images = []

    def guide(self, reason=None, ready=False, direction=None):
        count = len(self.views)
        text = reason or MESSAGES[self.direction]
        if self.ready_target is not None and not ready:
            # A usable target stays available while optional extra frames are
            # evaluated. A rejected extra frame must not ask the host to retry.
            ready = True
            text = "등록할 수 있습니다. 등록 완료를 눌러 주세요."
        progress = (f"촬영 각도 {count}/{self.REQUIRED_VIEWS}"
                    if count < self.REQUIRED_VIEWS else f"촬영한 각도 {count}개")
        return Guide("none" if ready else direction or self.direction,
                     f"{progress}. {text}", ready,
                     count, self.REQUIRED_VIEWS)

    def close_detail_visible(self, image, segmentation):
        if not has_close_detail(segmentation.mask):
            return False
        if self.views:
            return True
        _, _, width, height = segmentation.bbox
        _, _, box_width, box_height = self.region
        if max(width / box_width, height / box_height) < 2 / 3:
            return False
        # The wider box prompt can pick an unrelated background surface when
        # a thin object is still far away. Seed the detail bank from pixels
        # also supported by the independent center prompt.
        center_mask = segment(image, self.region).mask
        shared = cv2.bitwise_and(center_mask, segmentation.mask)
        shared_interior = cv2.erode(shared, np.ones((7, 7), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
        return (cv2.countNonZero(shared_interior) >= 256
                and cv2.countNonZero(shared) >= .8 * cv2.countNonZero(center_mask))

    def viewpoint_signature(self, matrix):
        x, y, width, height = self.region
        corners = np.array([[x, y], [x + width, y],
                            [x + width, y + height], [x, y + height]], np.float32)
        points = cv2.perspectiveTransform(corners.reshape(-1, 1, 2), matrix).reshape(-1, 2)
        points -= points.mean(axis=0)
        scale = np.sqrt(np.mean(np.sum(points ** 2, axis=1)))
        if not np.isfinite(scale) or scale < 1e-6:
            return None
        points /= scale
        base = corners - corners.mean(axis=0)
        base /= np.sqrt(np.mean(np.sum(base ** 2, axis=1)))
        u, _, vt = np.linalg.svd(points.T @ base)
        rotation = u @ vt
        if np.linalg.det(rotation) < 0:
            return None
        return points @ rotation

    def viewpoint_axis(self, signature):
        top = np.linalg.norm(signature[1] - signature[0])
        bottom = np.linalg.norm(signature[2] - signature[3])
        left = np.linalg.norm(signature[3] - signature[0])
        right = np.linalg.norm(signature[2] - signature[1])
        horizontal = (left - right) / (left + right)
        vertical = (top - bottom) / (top + bottom)
        if max(abs(horizontal), abs(vertical)) < self.MIN_AXIS_CUE:
            return None
        axis = "horizontal" if abs(horizontal) >= abs(vertical) else "vertical"
        cue = horizontal if axis == "horizontal" else vertical
        return axis, 1 if cue > 0 else -1

    def coverage_ready(self):
        if len(self.views) < self.REQUIRED_VIEWS:
            return False
        # Do not complete with a sequence of nearly identical or increasingly
        # noisy fits. Translation, zoom and roll are removed by the signature.
        span = max(
            float(np.sqrt(np.mean((one - other) ** 2)))
            for index, one in enumerate(self.view_signatures)
            for other in self.view_signatures[index + 1:]
        )
        return span >= 4 * self.MIN_VIEW_CHANGE

    def next_direction(self):
        # Cue signs describe image projections. The arrows request a capture direction.
        if 1 not in self.horizontal_signs:
            return "right"
        if -1 not in self.horizontal_signs:
            return "left"
        return "up" if 1 not in self.vertical_signs else "down"

    def add_view(self, frame, geometry, reference_index, timestamp):
        if len(self.views) >= MAX_REFERENCE_VIEWS:
            return False
        if self.already_observed(frame.image, self.segmentation.mask):
            return False
        transform = geometry.matrix @ self.transforms[reference_index]
        signature = self.viewpoint_signature(transform)
        if signature is None:
            return False
        if any(np.sqrt(np.mean((signature - prior) ** 2)) < self.MIN_VIEW_CHANGE
               for prior in self.view_signatures):
            return False
        observation = self.viewpoint_axis(signature)
        reference_image = refcodec.pack_reference(frame.image,self.segmentation.mask)
        self.views.append(frame.features.inside(frame.features.region))
        self.colors.append(self.object_color_signature(frame.image, self.segmentation))
        self.masks.append(self.mask_signature(self.segmentation))
        self.reference_images.append(reference_image)
        self.transforms.append(transform)
        self.view_signatures.append(signature)
        self.last_accepted_at = timestamp
        if observation is not None:
            axis, sign = observation
            signs = self.horizontal_signs if axis == "horizontal" else self.vertical_signs
            is_new_direction = sign not in signs
            self.horizontal_views += axis == "horizontal" and is_new_direction
            self.vertical_views += axis == "vertical" and is_new_direction
            signs.add(sign)
        return True

    def already_observed(self, image, mask):
        """Do not count a repeated view when two matchers estimate different warps."""
        for reference in self.reference_images:
            if tuple(reference.original_shape) != image.shape[:2]:
                continue
            x0, y0, x1, y1 = map(int, reference.crop_box)
            shared = (reference.mask > 0) & (mask[y0:y1, x0:x1] > 0)
            if np.count_nonzero(shared) < .85 * np.count_nonzero(reference.mask):
                continue
            # Compare the same sensor pixels inside the object. Ignore changes
            # in background, exposure offset and small video-compression noise.
            first = cv2.cvtColor(reference.rgb, cv2.COLOR_RGB2GRAY)[shared]
            current = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)[shared]
            delta = current.astype(np.int16) - first
            if np.percentile(np.abs(delta - np.median(delta)), 90) <= 4:
                return True
        return False

    def matches_initial_target(self, frame):
        reference = self.views[0]
        origin = self.compare_objects(reference, frame.features)
        # The detector's total output count is not a measure of how many
        # landmarks should survive a 3D viewpoint change. Require distributed
        # support on the selected object, not a fraction of every detected key.
        required_area = max(origin.required_coverage, 0.45 * coverage(reference.points, reference.region))
        required_cells = min(3,origin.required_cells)
        if (not origin.aligned or origin.coverage < required_area
                or origin.supported_cells < required_cells):
            return False
        observed = self.object_color_signature(frame.image, self.current_segmentation)
        if color_conflict(self.colors[0][:1], observed[:1]):
            return False
        # A shared label must not hide contradictory texture elsewhere on a
        # planar-looking object. Real nonplanar views need local warp tolerance.
        if any(self.object_spatial_evidence(view,frame.features) for view in self.views):
            return True
        stats = appearance_stats(self.first_rgb,self.first_mask,frame.image,
                                 self.current_segmentation.mask,origin.matrix)
        return appearance_accepted(stats,.8,.03)

    def mask_consistent(self, geometry, current_mask):
        """Require the immutable subject silhouette to support the fitted view.

        Descriptor centers in a small shared label must not make a fitted box
        sufficient proof of the rest of the object. The mask comes from RGB
        segmentation, never the renderer's object IDs or depth.
        """
        height, width = current_mask.shape
        pixels = np.diag([width, height, 1.0])
        normalized = np.diag([1.0 / width, 1.0 / height, 1.0])
        warped = cv2.warpPerspective(
            (self.first_mask > 0).astype(np.uint8),
            pixels @ geometry.matrix @ normalized, (width, height),
            flags=cv2.INTER_NEAREST,
        ).astype(bool)
        current = current_mask > 0
        intersection = np.count_nonzero(warped & current)
        return (intersection >= 0.5 * max(1, np.count_nonzero(warped))
                and intersection >= 0.5 * max(1, np.count_nonzero(current)))

    def recover_registration(self, image, timestamp):
        """Recover a stalled enrollment against the immutable native anchor."""
        if _fusion_capture is None or not self.views or self.ready_target is not None:
            return None
        seg = self.current_segmentation
        if seg is None or seg.bbox is None or self.already_observed(image, seg.mask):
            return None
        if timestamp - self.first_timestamp < 2 or timestamp - self.last_accepted_at < .6:
            return None
        frame = self.describe_object(image, seg)
        if frame.quality() != 'clear':
            return None
        color = self.object_color_signature(image, seg)
        if color_conflict(self.colors[0][:1], color[:1]):
            return None
        if self.anchor_provider is None:
            anchor = Target(self.views[:1], False, self.colors[:1], silhouettes=self.masks[:1],
                            reference_images=self.reference_images[:1])
            self.anchor_provider = _learned_identity.LearnedIdentity(anchor, None)
        provider = self.anchor_provider
        try:
            provider.prepare()
        except _fusion_capture.LearnedRuntimeUnavailable:
            return None
        observed = provider.model.extract(image, seg)
        if observed is None or provider.references[0] is None:
            return None
        fit = DetailRegistration.side_match(provider.model, provider.references[0], observed, 24, .84)
        if fit is None or not self.mask_consistent(fit, seg.mask):
            return None
        spatial = foreground_nonplanarity_robust(self.first_rgb, self.first_mask, image, seg.mask)
        if not spatial['spatial']:
            # A well-observed planar face can be a reference, but it cannot
            # count as depth. Require distributed foreground texture to agree.
            stats = appearance_stats(self.first_rgb, self.first_mask, frame.image, seg.mask, fit.matrix)
            if (stats['tiles'] < 6 or fit.inliers < 32 or
                    not appearance_accepted(stats, .8, .03)):
                return None
        previous = self.segmentation
        self.segmentation = seg
        if not self.add_view(frame, fit, 0, timestamp):
            self.segmentation = previous
            return None
        self.segment_confidences.append(float(seg.confidence))
        if self.coverage_ready():
            has_depth = spatial['spatial'] or any(
                self.object_spatial_evidence(one, other)
                for i, one in enumerate(self.views) for other in self.views[i + 1:])
            self.ready_target = Target(self.views.copy(), has_depth, self.colors.copy(), 4,
                                       self.masks.copy(), self.reference_images.copy())
            return self.guide("등록할 준비가 됐습니다. 촬영을 마쳐 주세요.", True)
        self.direction = self.next_direction()
        return self.guide()

    def observe(self, image, timestamp):
        self.observed_region = None
        if len(self.views) >= MAX_REFERENCE_VIEWS and not self.requires_close_detail:
            if self.ready_target is not None:
                return self.guide("등록할 준비가 됐습니다. 촬영을 마쳐 주세요.", True)
            return self.guide("비슷한 면만 보입니다. 타겟를 다시 선택하고 다른 면도 찍어 주세요.", direction="hold")
        segmentation = self.segment(image, self.region, prior=self.segmentation)
        if segmentation.bbox is not None and segmentation.confidence >= .5:
            self.observed_region = segmentation.bbox
        if segmentation.bbox is None or segmentation.confidence <= 0:
            direction = "closer" if self.requires_close_detail else "hold"
            return self.guide("타겟와 배경을 구분하기 어렵습니다. 타겟를 가운데에 더 크게 담아 주세요.", direction=direction)
        if self.requires_close_detail and not self.close_detail_visible(image, segmentation):
            return self.guide(MESSAGES["closer"], direction="closer")
        frame = self.describe_object(image, segmentation)
        self.current_segmentation = segmentation
        if self.view is None:
            quality = frame.quality(frame.features.region)
            if quality != "clear":
                self.registration_quality_issue = quality
                return self.guide(MESSAGES[quality], direction="hold")
            reference_image = refcodec.pack_reference(frame.image,segmentation.mask)
            self.segmentation = segmentation
            self.first_mask = segmentation.mask.copy()
            self.first_rgb = frame.image.copy()
            self.view = frame.features.inside(frame.features.region)
            self.color = self.object_color_signature(frame.image, segmentation)
            self.image = frame.jpeg()
            self.first_timestamp = timestamp
            self.views.append(self.view)
            self.colors.append(self.color)
            self.masks.append(self.mask_signature(segmentation))
            self.reference_images.append(reference_image)
            self.transforms.append(np.eye(3))
            self.view_signatures.append(self.viewpoint_signature(np.eye(3)))
            self.last_accepted_at = timestamp
            self.segment_confidences.append(float(segmentation.confidence))
            return self.guide()
        candidates = [self.compare_objects(view, frame.features) for view in self.views]
        reference_index = max(range(len(candidates)), key=lambda i: (candidates[i].aligned, candidates[i].score))
        geometry = candidates[reference_index]
        if not geometry.aligned:
            return self.guide(MESSAGES["target_lost"], direction="hold")
        quality = frame.quality(frame.features.region)
        if quality != "clear":
            self.registration_quality_issue = quality
            return self.guide(MESSAGES[quality], direction="hold")
        if not self.matches_initial_target(frame):
            return self.guide("처음 대상의 무늬가 넓게 보이도록 다시 맞추거나 각도를 조금 줄여 주세요.", direction="hold")
        origin = self.compare_objects(self.views[0], frame.features)
        if not self.mask_consistent(origin, segmentation.mask):
            return self.guide("처음 선택한 타겟의 전체 모습이 유지되도록 다시 맞춰 주세요.", direction="hold")
        if timestamp - self.last_accepted_at < 0.3:
            return self.guide()
        observed_color = self.object_color_signature(frame.image, segmentation)
        if color_conflict(self.colors[reference_index][:1], observed_color[:1]):
            return self.guide(MESSAGES["target_lost"], direction="hold")
        self.segmentation = segmentation
        if not self.add_view(frame, geometry, reference_index, timestamp):
            return self.guide("대상을 화면에 유지하며 안내 방향으로 위치를 더 옮겨 주세요.")
        self.segment_confidences.append(float(segmentation.confidence))
        if not self.coverage_ready():
            self.direction = self.next_direction()
            return self.guide()
        spatial = any(
            self.object_spatial_evidence(one, other)
            for index, one in enumerate(self.views)
            for other in self.views[index + 1:]
        )
        self.ready_target = Target(self.views.copy(), spatial,
                                   self.colors.copy(), registration_revision=4,
                                   silhouettes=self.masks.copy(),
                                   reference_images=self.reference_images.copy())
        return self.guide("등록할 수 있습니다. 다른 면을 더 촬영하거나 완료해 주세요.", True)

    def finish(self):
        if self.ready_target is None:
            return Outcome("retry", f"촬영한 각도 {len(self.views)}개. 같은 타겟의 다른 면도 보이게 다시 찍어 주세요.")
        image = self.image
        if self.first_rgb is not None and self.first_mask is not None:
            # Mark the foreground kept by registration on the original frame.
            # The context is useful when only part of the object was retained.
            preview = self.first_rgb.copy()
            outlines, _ = cv2.findContours(self.first_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(preview, outlines, -1, (20, 35, 35), 5, cv2.LINE_AA)
            cv2.drawContours(preview, outlines, -1, (130, 255, 80), 2, cv2.LINE_AA)
            encoded, jpeg = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if encoded:
                image = jpeg.tobytes()
        return Outcome(
            "registered", f"{len(self.ready_target.views)}개 각도에서 찍은 타겟를 등록했습니다.", image, self.ready_target.encode(),
            {
                "algorithm": "rootsift-native-multiview-v4",
                "views": len(self.ready_target.views),
                "reference_spatial": self.ready_target.spatial,
                "background_excluded": True,
                "minimum_segmentation_confidence": min(self.segment_confidences),
            },
        )


class DetailRegistration(ClassicalRegistration):
    """Register the user-framed detail, with native-pixel geometric support.

    This profile describes the selected part; it does not silently bind a
    cropped head to a separately observed full pole.
    """
    MAX_SIDE_FRAME_GAP = .8
    MAX_SIDE_MOTION_AGE = 1.2
    SIDE_FRAME_HISTORY = 4

    def __init__(self, requires_close_detail=False, include_body=False):
        self.requires_close_detail = requires_close_detail
        self.include_body = include_body
        super().__init__()
        self.segment=segment_with_context if include_body else segment_detail

    def set_region(self,region):
        changed=not hasattr(self,'region') or self.region!=region
        super().set_region(region)
        if changed:
            self.current_pixel_evidence=None
            self.reference_pixel_spatial=False
            self.latest_closeup_ready = False
            self.side_anchors = None
            self.side_provider = None
            self.side_history = []

    def guide(self, reason=None, ready=False, direction=None):
        if self.requires_close_detail:
            if direction in ('hold', 'closer'):
                return Guide(direction, reason, False, len(self.views), self.REQUIRED_VIEWS)
            if self.ready_target is not None and not (self.ready_target.spatial or self.reference_pixel_spatial):
                if len(self.views) >= MAX_REFERENCE_VIEWS:
                    text = "입체 움직임이 부족합니다. 촬영을 다시 시작해 옆으로 더 이동해 주세요."
                    return Guide('hold', text, False, len(self.views), self.REQUIRED_VIEWS)
                return Guide('right', "등록 부위를 화면에 두고 옆으로 더 이동해 주세요.", False,
                             len(self.views), self.REQUIRED_VIEWS)
        return super().guide(reason, ready, direction)

    def matches_initial_target(self,frame):
        reference=self.views[0]
        origin=self.compare_objects(reference,frame.features)
        required=max(origin.required_coverage,.45*coverage(reference.points,reference.region))
        if not origin.aligned or origin.coverage<required or origin.supported_cells<min(3,origin.required_cells):
            return False
        observed=self.object_color_signature(frame.image,self.current_segmentation)
        if color_conflict(self.colors[0][:1],observed[:1]):return False
        if any(self.object_spatial_evidence(view,frame.features) for view in self.views):return True
        stats=appearance_stats(self.first_rgb,self.first_mask,frame.image,self.current_segmentation.mask,origin.matrix)
        if appearance_accepted(stats,.8,.03):return True
        if self.current_pixel_evidence is None:
            self.current_pixel_evidence=foreground_nonplanarity_robust(
                self.first_rgb,self.first_mask,frame.image,self.current_segmentation.mask)
        return self.current_pixel_evidence['spatial']

    def add_view(self,frame,geometry,reference_index,timestamp):
        accepted=super().add_view(frame,geometry,reference_index,timestamp)
        if accepted and self.current_pixel_evidence:
            self.reference_pixel_spatial |= bool(self.current_pixel_evidence['spatial'])
        return accepted

    def observe(self, image, timestamp):
        self.current_pixel_evidence = None
        if self.side_anchors is None:
            guidance = super().observe(image, timestamp)
        else:
            guidance = self.observe_side(image, timestamp)
        if self.requires_close_detail and guidance.ready and self.side_anchors is None:
            self.side_anchors = self.ready_target
        self.latest_closeup_ready = guidance.ready
        return guidance

    def observe_side(self, image, timestamp):
        self.observed_region = None
        history = self.side_history
        self.side_history = []
        if len(self.views) >= MAX_REFERENCE_VIEWS:
            return self.guide("등록 자료를 충분히 확보했습니다. 완료해 주세요.", True)
        segmentation = self.segment(image, self.region, prior=self.segmentation)
        if segmentation.bbox is not None and segmentation.confidence >= .5:
            self.observed_region = segmentation.bbox
        if (segmentation.bbox is None or segmentation.confidence <= 0
                or not self.close_detail_visible(image, segmentation)):
            return self.guide(MESSAGES["closer"], direction="closer")
        frame = self.describe_object(image, segmentation)
        quality = frame.quality()
        if quality != 'clear':
            return self.guide(MESSAGES[quality], direction="hold")
        recognized = self.extend_side_views(frame, segmentation, timestamp, history)
        if recognized is None:
            self.current_segmentation = segmentation
            origin = self.compare_objects(self.views[0], frame.features)
            recognized = (self.matches_initial_target(frame)
                          and self.mask_consistent(origin, segmentation.mask))
        if not recognized:
            return self.guide("처음 등록한 부위가 다시 보이도록 각도를 조금 줄여 주세요.", direction="hold")
        return self.guide("등록할 수 있습니다. 다른 면을 더 촬영하거나 완료해 주세요.", True)

    @staticmethod
    def side_match(model, first, second, min_patches, min_ncc):
        start, end, scores = model.correspondences(first, second)
        fit = _learned_identity.geometry(first, second, start, end, scores)
        if not fit.confirmed or fit.inliers < 20:
            return None
        photo = _learned_identity.photometric_support(first, second, start, end, fit.matrix)
        similarity = photo['median_ncc']
        if photo['informative_patches'] < min_patches or similarity is None or similarity < min_ncc:
            return None
        return fit

    def extend_side_views(self, frame, segmentation, timestamp, history):
        """Use a local frame link and an immutable enrollment reference together."""
        if _fusion_capture is None:
            return None
        if self.side_provider is None:
            self.side_provider = _learned_identity.LearnedIdentity(self.side_anchors, None)
        provider = self.side_provider
        try:
            provider.prepare()
        except _fusion_capture.LearnedRuntimeUnavailable:
            return None
        observed = provider.model.extract(frame.image, segmentation)
        if observed is None:
            return False
        linked = (bool(history) and 0 < timestamp - history[-1][0] <= self.MAX_SIDE_FRAME_GAP
                  and self.side_match(provider.model, history[-1][1], observed, 24, .84) is not None)
        color = self.object_color_signature(frame.image, segmentation)
        anchors = self.side_anchors
        candidates = []
        for index, reference in enumerate(provider.references):
            fit = self.side_match(provider.model, reference, observed, 18 if linked else 24, .55 if linked else .84)
            if fit is None or color_conflict(anchors.colors[index][:1], color[:1]):
                continue
            overlap = silhouette_agreement(anchors.views[index], anchors.silhouettes[index], fit.matrix, segmentation.mask)
            if overlap >= .60:
                candidates.append((fit.inliers, index, fit))
        if not candidates:
            return False
        recent = history[-(self.SIDE_FRAME_HISTORY - 1):] if linked else []
        self.side_history = recent + [(timestamp, observed)]
        if len(recent) < 2:
            return True
        has_motion = any(
            foreground_nonplanarity_robust(prior.image, prior.mask, frame.image, segmentation.mask)['spatial']
            for time, prior in reversed(recent)
            if timestamp - time <= self.MAX_SIDE_MOTION_AGE
        )
        if not has_motion:
            return True
        _, index, fit = max(candidates)
        old_segmentation = self.segmentation
        self.segmentation = segmentation
        if not self.add_view(frame, fit, index, timestamp):
            self.segmentation = old_segmentation
            return True
        self.side_history = self.side_history[-1:]
        self.segment_confidences.append(float(segmentation.confidence))
        self.ready_target = Target(self.views.copy(), True, self.colors.copy(),
                                   registration_revision=5, silhouettes=self.masks.copy(),
                                   reference_images=self.reference_images.copy())
        return True

    def finish(self):
        if self.requires_close_detail and not self.latest_closeup_ready:
            return Outcome('retry', '가까운 부위를 여러 각도에서 확인한 뒤 등록을 완료해 주세요.')
        if self.ready_target is not None:
            self.ready_target.registration_revision=6 if self.include_body else 5
            self.ready_target.spatial |= self.reference_pixel_spatial
        result=super().finish()
        result.metrics.update(capture_profile='framed-detail-v5',
                              algorithm='rootsift-framed-detail-native-v5')
        if self.include_body:
            result.metrics.update(capture_profile='framed-body-v6',algorithm='rootsift-framed-body-native-v6')
        if self.side_anchors is not None and result.status == 'registered':
            result.metrics['additional_side_views'] = len(self.reference_images) - len(self.side_anchors.reference_images)
        return result


def prefer_framed_detail(image,classic_mask,boxed):
    """A central component may be only a small part of the framed subject.

    Choose once from native RGB and the user's framing, never a class, scene
    ID, query result, renderer mask or camera metadata. This is not approval.
    """
    if boxed.bbox is None or boxed.confidence<.55:return False
    if describe_object(image,boxed).quality()!='clear':return False
    if classic_mask is None or not np.any(classic_mask):return True
    if classic_mask.shape!=boxed.mask.shape:return False
    initial=classic_mask>0;complete=boxed.mask>0
    area=int(initial.sum())
    return np.count_nonzero(complete)>=4*area and np.count_nonzero(initial&complete)>=.85*area


def extends_past_framing(box, region):
    x,y,w,h = box
    left,top,width,height = region
    return (x < left-.02 or y < top-.02 or
            x+w > left+width+.02 or y+h > top+height+.02)


def segment_with_context(image, region, prior=None):
    # A close subject can extend beyond the default reticle. Expand only the
    # segmentation prompt; its center and all identity checks stay the same.
    if tuple(region) == DEFAULT_REGION:
        x,y,w,h = region
        margin = min(w,h)*.225
        region = (x-margin,y-margin,w+2*margin,h+2*margin)
    return segment_detail(image,region,prior)


class Registration:
    """Freeze a supported capture profile at the first accepted observation."""
    REFRAME_AFTER_SECONDS = 8.0
    REQUIRED_VIEWS=ClassicalRegistration.REQUIRED_VIEWS
    DIRECTIONS=ClassicalRegistration.DIRECTIONS
    MIN_VIEW_CHANGE=ClassicalRegistration.MIN_VIEW_CHANGE
    MIN_AXIS_CUE=ClassicalRegistration.MIN_AXIS_CUE

    def __init__(self, framing='auto', *, whole_candidate=False):
        if framing not in ('auto', 'detail'):
            raise ValueError('Unsupported registration framing')
        object.__setattr__(self, '_framing', framing)
        self._whole_candidate = whole_candidate and framing == 'auto'
        self._reset_capture()

    def _reset_capture(self):
        manual_detail = self._framing == 'detail'
        if self._whole_candidate:
            lane = DetailRegistration(include_body=True)
            lane.segment = self._segment_candidate
        else:
            lane = DetailRegistration(requires_close_detail=True) if manual_detail else ClassicalRegistration()
        object.__setattr__(self,'_capture',lane)
        object.__setattr__(self,'_profile_locked',manual_detail or self._whole_candidate)
        self._observed_candidate_box = None
        self._framing_started = None
        self._progress_at = None
        self._host_direction = 'right'
        self._host_horizontal = 'right'
        self._host_height = 'up'
        self._looking_for_face = False
        self._narrow_candidate = None
        self._explored_views = []

    def __getattr__(self,name):return getattr(self._capture,name)

    def __setattr__(self,name,value):
        if name.startswith('_'):object.__setattr__(self,name,value)
        else:setattr(self._capture,name,value)

    def set_region(self,region):
        if self._capture.region==region:return
        self._reset_capture()
        self._capture.set_region(region)

    def _segment_candidate(self, image, region, prior=None):
        return segment_detail(image, self._observed_candidate_box, prior, whole_candidate=True)

    def observe_candidate(self, image, timestamp, box):
        self._observed_candidate_box = box
        if box is None:
            self._capture.observed_region = None
            return self._capture.guide("선택한 타겟의 전체가 다시 보이도록 촬영해 주세요.", direction="hold")
        return self.observe(image, timestamp)

    def observe(self,image,timestamp):
        before = len(self._capture.views)
        result = self._observe_profile(image, timestamp)
        if self._whole_candidate and self._capture.observed_region is None:
            return self._capture.guide("타겟의 일부만 잡혔습니다. 몸체 전체가 보이도록 각도를 바꿔 주세요.", direction="hold")
        if (result.ready or self._framing == 'detail' or not self._capture.views
                or len(self._capture.views) >= MAX_REFERENCE_VIEWS
                or self._capture.registration_quality_issue in ('blur', 'too_dark')):
            return result
        # Once progress stalls, let the host correct the observed framing or
        # matching problem before showing another direction to explore.
        if (result.direction in ('hold', 'closer') and self._capture.last_accepted_at is not None
                and timestamp - self._capture.last_accepted_at >= self.REFRAME_AFTER_SECONDS):
            return result
        # Count only views the registration validator actually accepted. A camera
        # command, by itself, gives no information about where the host moved.
        count = len(self._capture.views)
        if self._progress_at is None or timestamp < self._progress_at:
            self._progress_at = timestamp
        if count > before:
            self._progress_at = timestamp
            if count == 3:
                self._host_direction = self._host_height
            elif self._host_direction in ('up', 'down'):
                self._host_direction = self._host_horizontal
        elif timestamp - self._progress_at >= .75:
            self._progress_at = timestamp
            if self._host_direction in ('left','right'):
                self._host_direction = self._host_height
                self._host_horizontal = 'left' if self._host_horizontal == 'right' else 'right'
            else:
                self._host_height = 'down' if self._host_height == 'up' else 'up'
                self._host_direction = self._host_horizontal
        self._host_direction = self._untried_direction(image, timestamp, self._host_direction)
        if result.direction == self._host_direction:
            return result
        return self._capture.guide(direction=self._host_direction, reason=MESSAGES[self._host_direction])

    def _untried_direction(self, image, timestamp, preferred):
        # When an instruction leads back to the same view, try an unexplored
        # path from there. This memory controls arrows only, never enrollment.
        seg = self._capture.current_segmentation
        if seg is None or seg.bbox is None:
            return preferred
        rows, cols = image.shape[:2]
        x, y, w, h = seg.bbox
        box = np.s_[max(0, int(y*rows)):min(rows, math.ceil((y+h)*rows)),
                    max(0, int(x*cols)):min(cols, math.ceil((x+w)*cols))]
        if not image[box].size:
            return preferred
        crop = cv2.bitwise_and(image[box], image[box], mask=seg.mask[box])
        sample = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (20, 16),
                            interpolation=cv2.INTER_AREA).astype(np.float32)
        sample -= sample.mean()
        for old, used in reversed(self._explored_views):
            if np.mean(np.abs(sample - old)) < 3:
                break
        else:
            used = {}
            self._explored_views.append((sample, used))
            if len(self._explored_views) > 128:
                self._explored_views.pop(0)
        # Allow enough time for a real user to react before changing the cue.
        if preferred in used and 0 <= timestamp - used[preferred] < .7:
            return preferred
        order = tuple(dict.fromkeys((preferred, self._host_horizontal, self._host_height,
                                     'right', 'up', 'left', 'down')))
        choice = min(order, key=lambda d: used.get(d, float('-inf')))
        used[choice] = timestamp
        return choice

    def _observe_profile(self,image,timestamp):
        if self._narrow_candidate is not None:
            candidate = self._narrow_candidate
            observed = candidate.observe(image, timestamp)
            if len(candidate.views) >= 2:
                # A genuinely slender object can still supply independently
                # aligned views. Adopt this one complete bank without mixing it.
                self._capture = candidate
                self._narrow_candidate = None
                self._profile_locked = True
                return observed
        if not self._profile_locked and self._capture.views:
            object.__setattr__(self,'_profile_locked',True)
        self._capture.current_segmentation = None
        self._capture.registration_quality_issue = None
        result=self._capture.observe(image,timestamp)
        if self._profile_locked and not result.ready and self._capture.views:
            lane = self._capture
            # Auto framing may select the box-prompted whole body or detail.
            # These lanes also need to recover compressed, rotated views against
            # the immutable first image. Explicit close-up has its own depth gate.
            if type(lane) is ClassicalRegistration or (
                    type(lane) is DetailRegistration and self._framing == 'auto'
                    and timestamp - lane.last_accepted_at >= 3):
                result = lane.recover_registration(image, timestamp) or result
        if self._profile_locked:return result
        boxed=segment_detail(image,self._capture.region,prior=None)
        initial=self._capture.first_mask
        # A clipped framing prompt can return no valid box even when its center
        # has a sharp label. Probe the surrounding body before fixing that label
        # as the sole immutable anchor. Keep the containment and quality gates.
        if (tuple(self.region)==DEFAULT_REGION and initial is not None
                and ((boxed.valid and boxed.bbox[3] >= .55*self.region[3])
                     or (not boxed.valid and cv2.boundingRect(initial)[3] >= .55*self.region[3]*image.shape[0]))):
            body=segment_with_context(image,self.region)
            if (body.valid and body.confidence>=.70 and extends_past_framing(body.bbox,self.region)
                    and .90*cv2.countNonZero(initial)<=cv2.countNonZero(cv2.bitwise_and(initial,body.mask))
                    and cv2.countNonZero(body.mask)>=1.8*cv2.countNonZero(initial)):
                detail=DetailRegistration(include_body=True)
                detail.set_region(self.region)
                observed=detail.observe(image,timestamp)
                if detail.views:
                    self._capture=detail
                    self._profile_locked=True
                    return observed
        if self._framing_started is None:
            self._framing_started = timestamp
        if boxed.bbox is not None and boxed.confidence >= .55:
            _, _, width, height = boxed.bbox
            rows, cols = image.shape[:2]
            # A box prompt that finds only a fragment of the center anchor
            # cannot establish that the whole subject is seen end-on.
            covers_anchor = initial is None or cv2.countNonZero(boxed.mask) >= .75 * cv2.countNonZero(initial)
            narrow = covers_anchor and width * cols < .70 * height * rows and width < .50 * self.region[2]
            self._looking_for_face = narrow
        if self._looking_for_face and timestamp - self._framing_started < 3.2:
            # A narrow end or its knob can have plenty of keypoints yet make
            # a poor first anchor. Explore before committing any reference.
            region = self._capture.region
            if self._narrow_candidate is None and self._capture.views:
                self._narrow_candidate = self._capture
            self._capture = ClassicalRegistration()
            self._capture.set_region(region)
            return Guide('right', '옆으로 이동해 모서리와 넓은 면을 함께 담아 주세요.',
                         captured_views=0, required_views=self.REQUIRED_VIEWS)
        self._narrow_candidate = None
        if initial is not None and boxed.bbox is not None and timestamp - self._framing_started < 2.:
            # A narrow end face or handle can dominate the center prompt.
            # Give the host time to reveal the body before fixing the first view.
            _, _, width, height = boxed.bbox
            rows, cols = image.shape[:2]
            if (width * cols < height * rows
                    and cv2.countNonZero(boxed.mask) > 4 * cv2.countNonZero(initial)):
                region = self._capture.region
                self._capture = ClassicalRegistration()
                self._capture.set_region(region)
                return Guide('right', '옆으로 조금 이동해 타겟의 넓은 면을 가운데에 담아 주세요.')
        if prefer_framed_detail(image,initial,boxed):
            detail=DetailRegistration()
            detail.set_region(self._capture.region)
            observed=detail.observe(image,timestamp)
            if detail.view is not None:
                object.__setattr__(self,'_capture',detail)
                object.__setattr__(self,'_profile_locked',True)
                return observed
        if self._capture.view is not None:
            object.__setattr__(self,'_profile_locked',True)
        return result

    def finish(self):return self._capture.finish()


class Verification:
    def __new__(cls,target, *, whole_object_segmenter=None):
        if target.registration_revision in (5, 6):
            if _fusion_capture is None:
                raise RuntimeError('Framed verification requires the fusion_capture module')
            segmenter=segment_with_context if target.registration_revision==6 else segment_detail
            return _fusion_capture.FusionVerification(target,Guide,Outcome,
                segmenter=segmenter,spatial_checker=foreground_nonplanarity_detail)
        if target.registration_revision == 4:
            if _fusion_capture is None:
                raise RuntimeError("Revision 4 verification requires the fusion_capture module")
            segmenter = (partial(whole_object_segmenter, references=target.reference_images)
                         if whole_object_segmenter is not None else None)
            return _fusion_capture.FusionVerification(target,Guide,Outcome,segmenter=segmenter)
        if target.registration_revision == 3:
            return ObjectVerification(target,Guide,Outcome)
        return RegistrationRequired(target,Guide,Outcome)
