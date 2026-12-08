"""Bounded feature proposal recovery must preserve identity acceptance gates."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
import numpy as np
from learned_identity import LearnedIdentity
from learned_matching import LearnedMatcher
from foreground import DETECTED_FOREGROUND
from matching import Match


class WeakFeatureRecoveryTests(unittest.TestCase):
    def provider(self):
        target=SimpleNamespace(reference_images=[object()])
        provider=LearnedIdentity(target,SimpleNamespace(currently_matched=False,anchor_time=0.))
        provider.model=Mock();provider.references=[object()]
        frame=SimpleNamespace(features=object())
        return provider,frame

    def test_successful_default_bank_does_not_load_recovery(self):
        provider,frame=self.provider()
        success=(Match(),0,True,frame.features)
        with patch.object(provider,'match_bank',return_value=success) as bank, \
                patch('learned_identity.get_recovery_matcher') as loader:
            self.assertIs(provider.match(frame,object(),0),success)
        self.assertEqual(bank.call_count,1)
        loader.assert_not_called()

    def test_failed_default_uses_one_recovery_bank_and_reuses_references(self):
        provider,frame=self.provider()
        recovery=Mock();recovery.extract.return_value=object()
        success=(Match(),0,True,frame.features)
        native=(np.zeros((12,12,3),np.uint8),np.ones((12,12),np.uint8),(0.,0.,1.,1.))
        with patch('learned_identity.get_recovery_matcher',return_value=recovery) as loader, \
                patch('learned_identity.unpack_reference',return_value=native) as unpack, \
                patch.object(provider,'match_bank',side_effect=[None,success,None,success]) as bank:
            provider.match(frame,object(),0)
            provider.match(frame,object(),.4)
        self.assertEqual(bank.call_count,4)
        loader.assert_called_once()
        unpack.assert_called_once()
        recovery.extract.assert_called_once()
        self.assertEqual(bank.call_args.args[-1],'aliked-weak-feature-recovery')
        self.assertEqual(bank.call_args.kwargs['indices'],[0])

    def test_failed_banks_do_not_return_confirmed_identity(self):
        provider,frame=self.provider()
        provider.recovery_model=Mock();provider.recovery_references=[object()]
        with patch.object(provider,'match_bank',return_value=None) as bank:
            matched,_,direct,_=provider.match(frame,object(),0)
        self.assertEqual(bank.call_count,2)
        self.assertFalse(matched.confirmed)
        self.assertFalse(direct)

    def test_unanchored_or_old_input_does_not_run_weak_recovery(self):
        for anchor,now in ((None,0.),(0.,2.01),(1.,0.)):
            provider,frame=self.provider()
            provider.primary.anchor_time=anchor
            with self.subTest(anchor=anchor,now=now), \
                    patch.object(provider,'match_bank',return_value=None) as bank, \
                    patch('learned_identity.get_recovery_matcher') as loader:
                matched,_,direct,_=provider.match(frame,object(),now)
            loader.assert_not_called()
            self.assertEqual(bank.call_count,1)
            self.assertFalse(matched.confirmed)
            self.assertFalse(direct)

    def test_weak_recovery_does_not_renew_the_strong_anchor(self):
        provider,frame=self.provider()
        provider.recovery_model=Mock();provider.recovery_references=[object()]
        success=(Match(),0,True,frame.features)
        with patch.object(provider,'match_bank',side_effect=[None,success,None]) as bank:
            provider.match(frame,object(),1.)
            provider.match(frame,object(),2.01)
        self.assertIsNone(provider.strong_match_time)
        self.assertEqual(bank.call_count,3)

    def test_invalid_detection_configuration_is_rejected_before_loading_models(self):
        for value in (0.,-1.,1.1,float('nan')):
            with self.subTest(value=value),self.assertRaises(ValueError):
                LearnedMatcher(detection_threshold=value)

    def test_default_geometry_ranks_at_most_two_recovery_references(self):
        provider,frame=self.provider()
        frame.image=np.zeros((16,16,3),np.uint8)
        model=Mock();model.extract.return_value=object()
        model.correspondences.return_value=(np.zeros((8,2)),np.zeros((8,2)),np.ones(8))
        matches=[Match(pairs=8,inliers=i+1,ratio=.5,coverage=.01) for i in range(6)]
        with patch('learned_identity.geometry',side_effect=matches), \
                patch('learned_identity.object_color_signature',return_value=(np.zeros((10,18),np.float32),None)):
            result=provider.match_bank(frame,object(),model,[object()]*6,'aliked-default')
        self.assertIsNone(result)
        self.assertEqual(provider.latest['recovery_candidates'],[5,4])

    def test_recovery_bank_retains_native_patch_threshold(self):
        provider,frame=self.provider()
        frame.image=np.zeros((16,16,3),np.uint8)
        provider.target.views=[object()];provider.target.silhouettes=[object()]
        provider.target.colors=[(np.zeros((10,18),np.float32),None)]
        model=Mock();model.extract.return_value=object()
        model.correspondences.return_value=(np.zeros((30,2)),np.zeros((30,2)),np.ones(30))
        match=Match(inliers=25,pairs=30,ratio=.9,coverage=.3,error=.001,
                    supported_cells=4,matrix=np.eye(3),region=(.1,.1,.8,.8))
        with patch('learned_identity.geometry',return_value=match), \
                patch('learned_identity.silhouette_agreement',return_value=1.), \
                patch('learned_identity.object_color_signature',return_value=(np.zeros((10,18),np.float32),None)):
            for patches,ncc,accepted in ((11,.99,False),(20,.79,False),(12,.81,True)):
                with self.subTest(patches=patches,ncc=ncc), \
                        patch('learned_identity.photometric_support',return_value={'informative_patches':patches,'median_ncc':ncc}):
                    result=provider.match_bank(frame,SimpleNamespace(mask=np.ones((16,16),np.uint8)),model,[object()],'aliked-weak-feature-recovery')
                    self.assertEqual(result is not None,accepted)

    def test_reflective_surface_needs_two_registered_views_with_distributed_aligned_patches(self):
        provider, frame = self.provider()
        frame.image = np.zeros((32, 32, 3), np.uint8)
        seg = SimpleNamespace(method=DETECTED_FOREGROUND, mask=np.ones((32, 32), np.uint8))
        ref = SimpleNamespace(bbox=(.1, .1, .8, .8))
        provider.target.views = [ref] * 3
        provider.target.silhouettes = [seg.mask] * 3
        color = np.ones(18, np.float32) / 18
        provider.target.colors = [(color, None)] * 3
        model = Mock()
        model.correspondences.return_value = (np.zeros((50, 2)), np.zeros((50, 2)), np.ones(50))
        fit = Match(inliers=40, pairs=50, ratio=.8, coverage=.3, error=.001,
                    supported_cells=4, matrix=np.eye(3), region=ref.bbox)
        strong = dict(aligned_patches=14, aligned_cells=4, median_ncc=.68, informative_patches=30)
        partial = dict(strong, aligned_patches=7, aligned_cells=2)
        with patch('learned_identity.geometry', return_value=Match()), \
                patch('learned_identity.affine_geometry', return_value=fit), \
                patch('learned_identity.silhouette_agreement', return_value=.9), \
                patch('learned_identity.object_color_signature', return_value=(color, None)):
            glare = dict(strong, median_ncc=.45, aligned_median_ncc=.52)
            across_views = dict(partial, aligned_patches=9)
            for evidence, accepted in (([strong], False), ([partial, partial], False), ([glare, glare], True),
                                       ([across_views, partial], False), ([across_views, partial, partial], True),
                                       ([strong, dict(partial, aligned_cells=1)], False), ([partial, strong], True)):
                with self.subTest(evidence=evidence), patch('learned_identity.photometric_support', side_effect=evidence):
                    result = provider.match_bank(frame, seg, model, [ref]*len(evidence), 'aliked-default')
                    self.assertEqual(result is not None, accepted)
                    if accepted:
                        self.assertEqual(provider.latest['corroborating_references'], list(range(len(evidence))))

    def test_tracking_needs_current_reference_support_and_cannot_extend_its_deadline(self):
        provider, frame = self.provider()
        provider.strong_match_time = 5.
        provider.anchor_observation = (object(), np.eye(3), 0)
        tracked = (Match(), 0, False, frame.features)
        with patch.object(provider,'match_bank',return_value=None), patch.object(provider,'track_confirmed_view',return_value=tracked) as bridge:
            self.assertFalse(provider.match(frame,object(),7.2)[0].confirmed)
            bridge.assert_not_called()
            provider.latest['supporting_views'] = [0]
            self.assertIs(provider.match(frame,object(),7.5), tracked)
            self.assertFalse(provider.match(frame,object(),8.1)[0].confirmed)
            bridge.assert_called_once()
