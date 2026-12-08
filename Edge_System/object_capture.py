"""Verification for foreground-only multiview targets (revision 3)."""

import cv2
import numpy as np
from dataclasses import replace

from foreground import DETECTED_FOREGROUND, segment
from matching import DEFAULT_REGION
from parallax import foreground_nonplanarity
from object_matching import (
    compare_objects, describe_object, object_color_signature, object_spatial_metrics,
    silhouette_agreement, project_object_region, descriptor_plane_support, registered_surface_changed,
    dimmed_reference_histogram,
)


class RegistrationRequired:
    """Read old artifacts for compatibility without applying unsafe approval."""
    def __init__(self,target,guide_type,outcome_type):
        self.Guide,self.Outcome = guide_type,outcome_type
        self.latest = None

    def set_region(self,region):
        pass

    def observe(self,image,timestamp):
        ok,content = cv2.imencode('.jpg',image)
        self.latest = content.tobytes() if ok else None
        return self.Guide('hold','이전 방식의 목표입니다. 방장이 타겟 영역을 다시 등록해야 합니다.')

    def finish(self):
        return self.Outcome('review','배경을 제외하지 않은 이전 목표는 자동 승인하지 않습니다. 목표를 다시 등록해 주세요.',
                            self.latest,metrics={'algorithm':'legacy-reenrollment-required','automatic_approval_disabled':True})


class ObjectVerification:
    def __init__(self,target,guide_type,outcome_type,identity_provider=None,segmenter=None,spatial_checker=None):
        self.target = target
        self.identity_provider = identity_provider
        self.segmenter,self.spatial_checker = segmenter,spatial_checker
        self.Guide,self.Outcome = guide_type,outcome_type
        self.frames = []
        self.segmentation = target.views[0].region
        self.matches = 0
        self.misses = 0
        self.spatial = False
        self.distributed_motion_run = 0
        self.distinct = False
        self.currently_matched = False
        self.color_conflicts = 0
        self.silhouette_conflicts = 0
        self.last_sample = None
        self.latest = None
        self.spatial_metrics = []
        self.match_metrics = []
        self.spatial_comparison_count = 0
        self.compared_frames = 0
        self.best = None
        self.direction = 'right'
        self.anchor_features = None
        self.anchor_time = None
        self.anchor_matrix = None
        self.anchor_reference = None
        self.current_low_light = False
        self.low_light_run = 0
        self.low_light_matches = 0
        self.last_frame = None
        self.last_segmentation = None
        self.on_region = None
        self.last_geometry = None
        self.last_reference_index = None
        self.last_direct = False
        self.last_identity_features = None

    def set_region(self,region):
        # This is a search hint only. Identity remains reference-conditioned.
        self.region = region

    @property
    def observed_region(self):
        segmentation = self.last_segmentation
        return segmentation.bbox if segmentation is not None and segmentation.valid else None

    @property
    def ready(self):
        return (self.currently_matched and len(self.frames)>=2 and self.distinct and self.spatial
                and (not self.current_low_light or self.low_light_run>=3))

    def observe(self,image,timestamp,prepared=None):
        Guide = self.Guide
        if prepared is None:
            segmentation = (self.segmenter or segment)(image,getattr(self,'region',DEFAULT_REGION),prior=self.segmentation)
            if self.on_region is not None:
                self.on_region(segmentation.bbox if segmentation.valid else None)
            frame = describe_object(image,segmentation,extra_limit=1100)
        else:
            frame,segmentation = prepared
        self.last_frame,self.last_segmentation = frame,segmentation
        self.last_geometry = None
        self.latest = frame.jpeg()
        self.currently_matched = False
        quality = frame.quality()
        self.current_low_light = quality=='too_dark'
        if self.current_low_light:
            interior = cv2.erode((frame.mask>0).astype(np.uint8),np.ones((3,3),np.uint8))>0
            sharp = np.count_nonzero(interior)>=64 and np.var(cv2.Laplacian(frame.gray,cv2.CV_32F)[interior])>=35
        else:
            sharp = True
        if segmentation.bbox is None or quality not in ('clear','too_dark') or not sharp:
            self.low_light_run = 0
            self.distributed_motion_run = 0
            return Guide('hold','타겟의 윤곽과 무늬가 선명하게 보이도록 촬영해 주세요.')
        if self.identity_provider is not None:
            match,index,direct,identity_features = self.identity_provider.match(frame,segmentation,timestamp)
        else:
            choices = [compare_objects(view,frame.features) for view in self.target.views]
            index = max(range(len(choices)),key=lambda i:(choices[i].confirmed,choices[i].score))
            match = choices[index]
            direct = match.confirmed
            identity_features = frame.features
            # A brief change of viewpoint may weaken direct reference matching.
            # Bridge only from a recently direct-confirmed object, with independent
            # surviving reference support. Never chain query anchors indefinitely.
            if (not direct and match.pairs>=7 and self.anchor_features is not None
                    and 0<=timestamp-self.anchor_time<=1.):
                continuity = compare_objects(self.anchor_features,frame.features)
                if continuity.confirmed:
                    matrix = continuity.matrix @ self.anchor_matrix
                    index = self.anchor_reference
                    region = project_object_region(self.target.views[index].region,matrix)
                    if region is not None:
                        match = replace(continuity,matrix=matrix,region=region)
            if not match.confirmed and frame.extra_features is not None:
                dense = frame.extra_features
                dense_choices = [compare_objects(view,dense) for view in self.target.views]
                dense_index = max(range(len(dense_choices)),key=lambda i:(dense_choices[i].confirmed,dense_choices[i].score))
                dense_match = dense_choices[dense_index]
                dense_direct = dense_match.confirmed
                if (not dense_direct and dense_match.pairs>=7 and self.anchor_features is not None
                        and 0<=timestamp-self.anchor_time<=1.):
                    continuity = compare_objects(self.anchor_features,dense)
                    if continuity.confirmed:
                        matrix = continuity.matrix @ self.anchor_matrix
                        dense_index = self.anchor_reference
                        region = project_object_region(self.target.views[dense_index].region,matrix)
                        if region is not None:
                            dense_match = replace(continuity,matrix=matrix,region=region)
                if dense_match.confirmed:
                    match,index,direct = dense_match,dense_index,dense_direct
                    identity_features = dense
        diagnostic = {'inliers':match.inliers,'pairs':match.pairs,'coverage':match.coverage,
                      'confirmed':match.confirmed,'reference_index':index}
        self.match_metrics.append(diagnostic)
        self.compared_frames += 1
        self.match_metrics = self.match_metrics[-8:]
        if self.current_low_light and (not direct or match.inliers<20 or match.ratio<.65):
            self.low_light_run = 0
            self.distributed_motion_run = 0
            return Guide('hold','어두운 장면입니다. 밝은 곳에서 타겟를 더 선명하게 촬영해 주세요.')
        if not match.confirmed:
            self.low_light_run = 0
            self.misses += 1
            self.frames.clear()
            self.spatial = self.distinct = False
            self.distributed_motion_run = 0
            return Guide('hold','등록한 타겟의 전체 모습이 보이도록 맞춰 주세요.')
        overlap = silhouette_agreement(self.target.views[index],self.target.silhouettes[index],match.matrix,segmentation.mask)
        diagnostic['silhouette_agreement'] = float(overlap)
        current_color = object_color_signature(image,segmentation)
        color_a,color_b = self.target.colors[index][0],current_color[0]
        conflict = (color_a.sum()>.9 and color_b.sum()>.9
                    and cv2.compareHist(color_a,color_b,cv2.HISTCMP_BHATTACHARYYA)>.55)
        references = getattr(self.target, 'reference_images', ())
        if conflict and direct and match.inliers >= 18 and overlap >= .75 and references and index < len(references):
            predicted = dimmed_reference_histogram(references[index], image[segmentation.mask > 0])
            if predicted is not None and predicted.sum() > .9:
                conflict = cv2.compareHist(predicted, color_b, cv2.HISTCMP_BHATTACHARYYA) > .55
        if not conflict and overlap >= .5 and references and index < len(references):
            conflict = registered_surface_changed(references[index], image, segmentation.mask, match.matrix)
        if overlap < .5 or conflict:
            self.low_light_run = 0
            self.color_conflicts += int(conflict)
            self.silhouette_conflicts += int(overlap<.5)
            self.misses += 1
            self.frames.clear()
            self.spatial = self.distinct = False
            self.distributed_motion_run = 0
            return Guide('hold','대상의 일부 무늬만 맞거나 전체 모습이 다릅니다.')
        self.currently_matched = True
        self.last_geometry = match
        self.last_reference_index = index
        self.last_direct = direct
        self.last_identity_features = identity_features
        self.segmentation = segmentation
        if direct:
            self.anchor_features = identity_features
            self.anchor_time = timestamp
            self.anchor_matrix = match.matrix
            self.anchor_reference = index
        if self.last_sample is not None and timestamp-self.last_sample<.2:
            return Guide(self.direction,'타겟를 유지하며 조금 옆으로 이동해 주세요.',self.ready)
        # Full-object detection and matching can take over two seconds on the
        # edge CPU. Both samples must still independently pass identity checks.
        sample_gap = 3.0 if getattr(segmentation, 'method', None) == DETECTED_FOREGROUND else 2.0
        if self.last_sample is not None and timestamp-self.last_sample>sample_gap:
            self.frames.clear()
            self.spatial = self.distinct = False
            self.distributed_motion_run = 0
            self.low_light_run = 0
        self.last_sample = timestamp
        self.matches += 1
        self.low_light_run = self.low_light_run+1 if self.current_low_light else 0
        self.low_light_matches += int(self.current_low_light)
        if self.best is None or match.score>self.best[0]:
            self.best = (match.score,self.latest)
        x,y,w,h = segmentation.bbox
        rows,cols = frame.gray.shape
        foreground_gray = frame.gray.copy()
        foreground_gray[segmentation.mask==0] = 0
        signature = cv2.resize(foreground_gray[round(y*rows):round((y+h)*rows),round(x*cols):round((x+w)*cols)],(64,48)).astype(np.float32)
        signature -= signature.mean()
        adjacent_motion = False
        for prior,appearance in self.frames:
            delta = float(np.mean(np.abs(signature-appearance)))
            movement = max(abs(a-b) for a,b in zip(prior.features.region,frame.features.region))
            if delta>=1.8 or movement>=.008:
                self.distinct = True
                metrics = object_spatial_metrics(prior.features,frame.features)
                metrics['method'] = 'rootsift-epipolar-coarse'
                if (not metrics['spatial'] and prior.extra_features is not None
                        and frame.extra_features is not None):
                    metrics = object_spatial_metrics(prior.extra_features,frame.extra_features)
                    metrics['method'] = 'rootsift-epipolar-dense'
                if not metrics['spatial']:
                    metrics = (self.spatial_checker or foreground_nonplanarity)(prior.image,prior.mask,frame.image,frame.mask)
                    metrics['method'] = 'foreground-klt'
                if metrics['spatial'] or metrics.get('distributed_motion'):
                    # Long-baseline optical flow can lock onto a different copy
                    # of the same texture. Verify against independent native descriptors.
                    plane = descriptor_plane_support(prior, frame)
                    if plane is not None:
                        metrics.update(spatial=False, distributed_motion=False, descriptor_plane=plane)
                self.spatial_metrics.append(metrics)
                self.spatial_comparison_count += 1
                self.spatial_metrics = self.spatial_metrics[-8:]
                self.spatial = self.spatial or metrics['spatial']
                if prior is self.frames[-1][0]:
                    adjacent_motion = bool(metrics.get('distributed_motion'))
        self.distributed_motion_run = self.distributed_motion_run + 1 if adjacent_motion else 0
        if self.distributed_motion_run >= 2:
            self.spatial = True
        self.frames.append((frame,signature))
        self.frames = self.frames[-9:]
        return Guide('none' if self.ready else self.direction,
                     '등록한 타겟의 여러 면을 확인했습니다.' if self.ready else '타겟를 화면에 두고 옆으로 조금 움직여 주세요.',self.ready)

    def finish(self):
        Outcome = self.Outcome
        if self.ready:
            status,reason = 'approved','타겟의 무늬가 일치하고, 다른 각도에서도 입체적인 모습이 확인됐습니다.'
        elif self.currently_matched and len(self.frames)>=2 and self.distinct:
            status,reason = 'review','타겟의 무늬는 일치합니다. 이 영상만으로 실물인지 확인하기 어려워 방장의 확인이 필요합니다.'
        elif self.currently_matched:
            status,reason = 'retry','타겟를 화면에 두고 옆으로 움직여 다른 면도 찍어 주세요.'
        elif self.misses>=3:
            status,reason = 'rejected','여러 장면에서 등록 타겟의 특징과 전체 모습이 일치하지 않았습니다.'
        else:
            status,reason = 'retry','타겟의 무늬가 선명하게 보이도록 두세 각도에서 다시 찍어 주세요.'
        evidence = self.best[1] if self.best and self.currently_matched else self.latest
        return Outcome(status,reason,evidence,metrics={
            'algorithm':'rootsift-object-multiview-v3','background_excluded':True,
            'matched_samples':self.matches,'clear_mismatches':self.misses,
            'current_matching_samples':len(self.frames),'distinct_observations':self.distinct,
            'reference_spatial':self.target.spatial,'observed_spatial':self.spatial,
            'chromatic_conflicts':self.color_conflicts,'silhouette_conflicts':self.silhouette_conflicts,
            'spatial_comparisons':self.spatial_metrics,'object_matches':self.match_metrics,
            'spatial_comparison_count':self.spatial_comparison_count,'compared_frames':self.compared_frames,
            'distributed_motion_run':self.distributed_motion_run,
            'low_light_matched_samples':self.low_light_matches,'low_light_strong_run':self.low_light_run,
            'latest_frame_low_light':self.current_low_light,
        })
