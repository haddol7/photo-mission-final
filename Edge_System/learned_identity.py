"""Appearance-checked learned correspondences; never a depth decision."""
from types import SimpleNamespace
import cv2
from matching import Match
from foreground import Segmentation, DETECTED_FOREGROUND
from reference_images import unpack_reference
from object_matching import silhouette_agreement,object_color_signature
from learned_matching import get_matcher,get_recovery_matcher,geometry,affine_geometry
from photometric import photometric_support


class LearnedIdentity:
    def __init__(self,target,primary):
        self.target,self.primary = target,primary
        self.model = None
        self.references = None
        self.latest = {}
        self.calls = 0
        self.recovery_model = None
        self.recovery_references = None
        self.strong_match_time = None

    def prepare(self):
        if self.model is None:
            self.model = get_matcher()
            self.references = []
            for stored in self.target.reference_images:
                image,mask,bbox = unpack_reference(stored)
                self.references.append(self.model.extract(image,Segmentation(mask,bbox,1.,'stored-rgb-mask')))

    def match(self,frame,segmentation,timestamp):
        primary = self.primary
        if primary.currently_matched and primary.last_geometry is not None:
            self.strong_match_time=timestamp
            self.latest = {'source':'rootsift','reference':primary.last_reference_index}
            return (primary.last_geometry,primary.last_reference_index,primary.last_direct,primary.last_identity_features)
        self.prepare()
        self.calls += 1
        found=self.match_bank(frame,segmentation,self.model,self.references,'aliked-default')
        if found is not None:
            self.strong_match_time=timestamp
            return found
        default_pairs=self.latest.get('best_pairs',0)
        candidates=self.latest.get('recovery_candidates',list(range(min(2,len(self.references)))))
        # Bridge a short angle/appearance change only after independent strong
        # identity. Do not spend a second extraction bank on arbitrary new input
        # or let weak recovery perpetually renew its own anchor.
        anchors=(self.strong_match_time,getattr(primary,'anchor_time',None))
        anchored=any(t is not None and 0 <= timestamp-t <= 2. for t in anchors)
        if self.target.reference_images and anchored:
            if self.recovery_model is None:
                self.recovery_model=get_recovery_matcher()
                self.recovery_references=[None]*len(self.target.reference_images)
            for index in candidates:
                if self.recovery_references[index] is None:
                    image,mask,bbox=unpack_reference(self.target.reference_images[index])
                    self.recovery_references[index]=self.recovery_model.extract(
                        image,Segmentation(mask,bbox,1.,'stored-rgb-mask'))
            found=self.match_bank(frame,segmentation,self.recovery_model,
                                  self.recovery_references,'aliked-weak-feature-recovery',indices=candidates)
            if found is not None:
                return found
        return Match(pairs=max(default_pairs,self.latest.get('best_pairs',0))),0,False,frame.features

    def match_bank(self,frame,segmentation,model,references,extraction,indices=None):
        observed = model.extract(frame.image,segmentation)
        self.latest = {'source':'learned','accepted':False,'informative_patches':0}
        self.latest['extraction']=extraction
        if observed is None:
            return None
        current_color = object_color_signature(frame.image,segmentation)[0]
        best_pairs = 0
        ranks=[]
        supporters = []
        strong_view = None
        whole = extraction == 'aliked-default' and getattr(segmentation, 'method', None) == DETECTED_FOREGROUND
        for index in (range(len(references)) if indices is None else indices):
            reference=references[index]
            start,end,scores = model.correspondences(reference,observed)
            best_pairs = max(best_pairs,len(start))
            matched = geometry(reference,observed,start,end,scores)
            ranks.append((matched.score,len(start),-index))
            if not matched.confirmed and not whole:
                continue
            color = self.target.colors[index][0]
            color_distance = (cv2.compareHist(color,current_color,cv2.HISTCMP_BHATTACHARYYA)
                              if color.sum()>.9 and current_color.sum()>.9 else None)
            if color_distance is not None and color_distance > .55:
                continue
            if matched.confirmed:
                overlap = silhouette_agreement(self.target.views[index],self.target.silhouettes[index],matched.matrix,segmentation.mask)
                if overlap >= .5:
                    photo = photometric_support(reference,observed,start,end,matched.matrix)
                    if photo['informative_patches'] >= 12 and photo['median_ncc'] is not None and photo['median_ncc'] >= .8:
                        self.latest.update(accepted=True, reference=index, informative_patches=photo['informative_patches'],
                                           median_ncc=photo['median_ncc'])
                        return matched,index,True,frame.features
            if not whole or color_distance is None or color_distance > .25:
                continue
            # Reflections on a curved surface move between views. Back up a
            # distributed patch match with an independent registered angle.
            aligned = affine_geometry(reference, observed, start, end)
            if not aligned.confirmed:
                continue
            overlap = silhouette_agreement(self.target.views[index],self.target.silhouettes[index],aligned.matrix,segmentation.mask)
            if overlap < .75:
                continue
            photo = photometric_support(reference,observed,start,end,aligned.matrix,aligned_region=reference.bbox)
            if (photo['aligned_patches'] < 6 or photo['aligned_cells'] < 2
                    or photo['median_ncc'] < .60):
                continue
            supporters.append(index)
            if (photo['aligned_patches'] >= 12 and photo['aligned_cells'] >= 3
                    and aligned.inliers >= 30 and aligned.coverage >= .20 and overlap >= .80):
                strong_view = (aligned, index, photo)
            if len(supporters) >= 2 and strong_view is not None:
                fit, best_index, best_photo = strong_view
                self.latest.update(accepted=True, reference=best_index, corroborating_references=supporters,
                                   informative_patches=best_photo['informative_patches'], median_ncc=best_photo['median_ncc'])
                return fit,best_index,True,frame.features
        self.latest['best_pairs']=best_pairs
        self.latest['recovery_candidates']=[-row[2] for row in sorted(ranks,reverse=True)[:2]]
        return None
