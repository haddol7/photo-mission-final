"""Preserve the measured classical lane; add fine-appearance recovery only.

Learned model point jitter is never used as depth. Both lanes share the same
RGB-derived mask, raw quality policy and original pixel-motion validation.
"""
import cv2
import numpy as np

from object_capture import ObjectVerification
from parallax import foreground_nonplanarity_detail
from learned_identity import LearnedIdentity
from learned_matching import LearnedRuntimeUnavailable
from object_matching import has_close_detail, registered_surface_changed
from foreground import DETECTED_FOREGROUND


class ViewpointGuidance:
    """Choose the next camera translation using only observations up to this frame."""
    opposite = {'right':'left', 'left':'right', 'up':'down', 'down':'up'}
    directions = {'right':'오른쪽으로', 'left':'왼쪽으로', 'up':'위로', 'down':'아래로'}

    def __init__(self):
        self.previous = None
        self.timestamp = None
        self.action = None
        self.had_match = False
        self.last_vertical = None
        self.horizontal = 'right'
        self.last_change = None
        self.probed_gap = False
        self.last_plane_fraction = None
        self.weak_start = None
        self.search_since = None

    def next(self, guide, lane, timestamp, Guide):
        frame = lane.last_frame
        if guide.ready or guide.direction == 'closer' or frame is None:
            return guide
        if self.timestamp is not None and not 0 <= timestamp - self.timestamp <= 5:
            self.__init__()
        self.timestamp = timestamp
        seg = lane.last_segmentation
        valid = seg is not None and seg.bbox is not None and seg.confidence >= .5
        matched = lane.currently_matched
        if matched or not valid:
            self.search_since = None
        elif self.search_since is None:
            self.search_since = timestamp
        if not matched and self.had_match and self.action in self.opposite:
            self.had_match = False
            self.previous = None
            self.action = self.opposite[self.action]
            if self.action in ('left','right'):
                self.horizontal = self.action
            return Guide(self.action, f'무늬 일치가 끊겼습니다. {self.directions[self.action]} 조금 돌아가 주세요.')
        quality = frame.quality() if not matched else 'clear'
        if (not matched and valid and quality == 'clear'
                and (getattr(seg, 'method', None) == DETECTED_FOREGROUND or timestamp - self.search_since >= 3)):
            # A detected outline supplies no evidence about which side carries
            # the registered markings. Give directional cues after an identity lock.
            self.previous = self.action = None
            return Guide('hold', '등록 사진과 같은 면의 무늬가 보이게 비춰 주세요.')
        weak = not matched and (not valid or quality not in ('clear','too_dark')
                                or lane.color_conflicts or lane.silhouette_conflicts)
        if weak and self.previous is not None and self.action and not self.probed_gap:
            self.probed_gap = True
            return Guide(self.action, f'무늬가 희미합니다. {self.directions[self.action]} 조금 더 움직여 다른 면을 보여 주세요.')
        if weak:
            if self.previous is None and quality in ('few_features', 'target_lost', 'clear') and guide.direction == 'hold':
                if self.weak_start is None:
                    self.weak_start = timestamp
                elif timestamp - self.weak_start >= .35:
                    direction = 'right' if timestamp - self.weak_start < 1.2 else 'up'
                    return Guide(direction, f'타겟의 무늬가 보이도록 {self.directions[direction]} 조금 움직여 주세요.')
            else:
                self.weak_start = None
            return guide
        self.weak_start = None
        self.probed_gap = False
        if not valid:
            self.previous = self.action = None
            return guide
        rows, cols = frame.gray.shape
        x,y,w,h = seg.bbox
        x1,y1 = max(0, int(x*cols)), max(0, int(y*rows))
        x2,y2 = min(cols, round((x+w)*cols)), min(rows, round((y+h)*rows))
        mask = seg.mask[y1:y2,x1:x2]
        if mask.size == 0 or cv2.countNonZero(mask) < 64:
            return guide
        crop = cv2.bitwise_and(frame.gray[y1:y2,x1:x2], frame.gray[y1:y2,x1:x2], mask=mask)
        signature = cv2.resize(crop,(24,18),interpolation=cv2.INTER_AREA).astype(np.float32)
        signature -= signature.mean()
        moved = self.previous is not None and np.mean(np.abs(signature-self.previous)) >= 2
        if self.previous is None or moved:
            self.previous = signature
            self.last_change = timestamp
        comparison = lane.spatial_metrics[-1] if matched and lane.spatial_metrics else {}
        plane_fraction = (comparison.get('off_fraction')
                          if comparison.get('foreground_tracks', 0) >= 80 else None)
        if self.action is None:
            # Preserve a strong first match long enough to measure horizontal parallax.
            strong = matched and lane.last_geometry is not None and lane.last_geometry.inliers >= 20
            self.action = 'up' if not strong and w*cols > 1.4*h*rows else self.horizontal
        elif not moved and self.last_change is not None and timestamp-self.last_change >= .8:
            # No scene response to the previous suggestion (e.g. a blocked side).
            self.action = 'up' if self.action in ('right','left') else self.horizontal
            self.last_change = timestamp
        elif moved:
            if self.action in ('up','down'):
                self.last_vertical = timestamp
                # Turning further toward a broad flat face can *reduce* useful
                # parallax. Explore the other side when two measured views agree.
                if (self.last_plane_fraction is not None and plane_fraction is not None
                        and max(self.last_plane_fraction, plane_fraction) < .05):
                    self.horizontal = self.opposite[self.horizontal]
                self.action = self.horizontal
            elif (matched and lane.distinct and not lane.spatial and
                  (self.last_vertical is None or timestamp-self.last_vertical >= 1.2)):
                self.action = 'up'
            elif not matched and self.last_vertical is None:
                self.action = 'up'
        self.had_match = matched
        self.last_plane_fraction = plane_fraction
        direction = self.directions[self.action]
        if not matched:
            return Guide(self.action, f'등록한 무늬를 찾는 중입니다. 타겟을 화면에 두고 {direction} 조금 움직여 주세요.')
        return Guide(self.action, f'{direction} 움직여 모서리와 옆면을 함께 담아 주세요.')


class FusionVerification:
    def __init__(self,target,guide_type,outcome_type,segmenter=None,spatial_checker=None):
        policy={}
        if segmenter is not None:policy['segmenter']=segmenter
        if spatial_checker is not None:policy['spatial_checker']=spatial_checker
        self.primary = ObjectVerification(target,guide_type,outcome_type,**policy)
        self.provider = LearnedIdentity(target,self.primary)
        self.secondary = ObjectVerification(target,guide_type,outcome_type,self.provider,**policy)
        self.Guide = guide_type
        self.learned_unavailable = None
        self.use_night_recovery = getattr(target, 'registration_revision', 0) in (4, 5, 6) and target.spatial
        self.night = None
        self.dark_at = None
        self.previous_raw = None
        self.channel_support = ()
        self.viewpoint = ViewpointGuidance()

    @property
    def ready(self):
        return self.primary.ready or (self.secondary is not None and self.secondary.ready) or bool(self.channel_support)

    @property
    def segmentation(self):
        return self.primary.segmentation

    @property
    def observed_region(self):
        return self.primary.observed_region or (self.night.primary.observed_region if self.channel_support else None)

    @property
    def current_low_light(self):
        # Both lanes receive the identical prepared RGB frame and quality check.
        return self.primary.current_low_light

    def set_region(self,region):
        self.viewpoint = ViewpointGuidance()
        self.night = self.dark_at = self.previous_raw = None
        self.channel_support = ()
        self.primary.set_region(region)
        if self.secondary is not None:
            self.secondary.set_region(region)

    def observe(self,image,timestamp):
        guide = self._verify_frame(image,timestamp)
        if guide.ready:
            return guide
        lane = self.primary
        if self.secondary is not None and self.secondary.currently_matched and not lane.currently_matched:
            lane = self.secondary
        return self.viewpoint.next(guide, lane, timestamp, self.Guide)

    def _verify_frame(self,image,timestamp):
        self.channel_support = ()
        guide = self._observe_rgb(image, timestamp)
        if guide.ready or not self.use_night_recovery:
            self.night = self.dark_at = self.previous_raw = None
            return guide
        if self.dark_at is not None and not 0 <= timestamp - self.dark_at <= 1.2:
            self.night = self.dark_at = self.previous_raw = None
        if self.primary.current_low_light:
            self.dark_at = timestamp
        if self.dark_at is None:
            return guide
        if self.night is None:
            self.night = FusionVerification(self.primary.target, self.Guide, self.primary.Outcome,
                                           self.primary.segmenter, self.primary.spatial_checker)
            if hasattr(self.primary, 'region'):
                self.night.set_region(self.primary.region)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        enhanced = cv2.createCLAHE(2.2, (8, 8)).apply(gray)
        self.night._observe_rgb(cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR), timestamp)
        lane = self.night.primary
        if self.night.secondary is not None and self.night.secondary.ready:
            lane = self.night.secondary
        elif not lane.currently_matched and self.night.secondary is not None:
            lane = self.night.secondary
        previous = self.previous_raw
        self.previous_raw = None
        if not lane.currently_matched:
            return guide
        anchored = (previous is not None and previous[3] == lane.last_reference_index
                    and previous[4] and lane.anchor_time == previous[0]
                    and lane.last_geometry.inliers >= 20)
        if not (lane.last_direct or anchored):
            return guide
        mask = lane.last_segmentation.mask
        self.previous_raw = (timestamp, image, mask, lane.last_reference_index, lane.last_direct)
        if lane.ready and previous is not None and .2 <= timestamp - previous[0] <= 1.:
            references = getattr(self.primary.target, 'reference_images', ())
            if references and registered_surface_changed(references[lane.last_reference_index],
                                                         image, mask, lane.last_geometry.matrix):
                return guide
            channels = []
            for channel in range(3):
                first = cv2.cvtColor(previous[1][:,:,channel], cv2.COLOR_GRAY2BGR)
                current = cv2.cvtColor(image[:,:,channel], cv2.COLOR_GRAY2BGR)
                if foreground_nonplanarity_detail(first, previous[2], current, mask)['spatial']:
                    channels.append(channel)
            if len(channels) >= 2:
                self.channel_support = tuple(channels)
                return self.Guide('none', '야간 표면 특징과 원본 영상의 입체 움직임을 확인했습니다.', True)
        return guide

    def _observe_rgb(self,image,timestamp):
        first = self.primary.observe(image,timestamp)
        if self.secondary is None:
            return first
        # An active second verifier needs this frame to complete the same
        # consecutive motion intervals if its identity matcher is needed later.
        # Its provider reuses the primary identity result for this frame.
        if self.primary.ready and not (
                self.primary.distributed_motion_run >= 2 and self.secondary.currently_matched):
            return first
        try:
            second = self.secondary.observe(image,timestamp,
                        prepared=(self.primary.last_frame,self.primary.last_segmentation))
        except LearnedRuntimeUnavailable as error:
            # Keep the independently verified classical lane available, and
            # discard all secondary readiness; never approve via a broken model.
            self.learned_unavailable = str(error)
            self.secondary = None
            return first
        if self.primary.ready:
            return first
        if self.secondary.ready:
            return second
        frame = self.primary.last_frame
        if (frame is not None and not self.primary.current_low_light
                and frame.features.region[2] / frame.features.region[3] < .18
                and not has_close_detail(frame.mask)):
            return self.Guide('closer', '대상의 볼트나 접합부가 더 크게 보이도록 가까이 이동해 주세요.')
        return second if self.secondary.currently_matched else first

    def finish(self):
        if self.channel_support:
            result = self.night._finish_rgb()
            result.image = self.primary.latest
            result.metrics.update(night_recovery=True, native_bgr_motion_channels=self.channel_support)
            return result
        return self._finish_rgb()

    def _finish_rgb(self):
        first = self.primary.finish()
        if self.secondary is None:
            first.metrics['learned_runtime_unavailable'] = self.learned_unavailable
            return first
        second = self.secondary.finish()
        if first.status=='approved':
            return first
        if second.status=='approved':
            second.metrics.update(identity_backend='aliked-lightglue-with-photometric-check',
                learned_checks=self.provider.calls,photometric_check=self.provider.latest,
                primary_status=first.status)
            return second
        if self.secondary.currently_matched and first.status in ('rejected','retry'):
            second.metrics.update(identity_backend='aliked-lightglue-with-photometric-check',
                learned_checks=self.provider.calls,photometric_check=self.provider.latest,
                primary_status=first.status)
            return second
        return first
