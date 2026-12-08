"""Per-artifact capture policy and native storage; no inference or downloads."""
from dataclasses import replace
from io import BytesIO
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED
from types import SimpleNamespace

import cv2
import numpy as np

import capture
from capture import Target, Verification
from matching import Features, Match
from reference_images import pack_reference, unpack_reference


def unpack(content):
    with np.load(BytesIO(content), allow_pickle=False) as archive:
        return {name: archive[name].copy() for name in archive.files}


def pack(values):
    stream=BytesIO()
    np.savez_compressed(stream, **values)
    return stream.getvalue()


def replace_member(content, name, replacement, duplicate=False):
    import warnings
    stream=BytesIO()
    with ZipFile(BytesIO(content)) as old, ZipFile(stream, 'w') as new:
        for member in old.infolist():
            new.writestr(member.filename, replacement if member.filename==name else old.read(member))
        if duplicate:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                new.writestr(name,replacement)
    return stream.getvalue()


class TargetV5Tests(unittest.TestCase):
    def test_replaced_label_is_detected_but_dimmer_label_is_retained(self):
        from object_matching import registered_surface_changed, dimmed_reference_histogram
        mask = np.full((100, 60), 255, np.uint8)
        image = np.full((100, 60, 3), (140, 135, 130), np.uint8)
        image[25:75] = (198, 158, 215)
        reference = pack_reference(image, mask)
        changed = image.copy()
        changed[25:75] = (225, 180, 85)
        dark = np.rint(255 * (image / 255) ** 2.4).astype(np.uint8)
        self.assertTrue(registered_surface_changed(reference, changed, mask, np.eye(3)))
        self.assertFalse(registered_surface_changed(reference, dark, mask, np.eye(3)))
        self.assertIsNotNone(dimmed_reference_histogram(reference, dark[mask > 0]))
        self.assertIsNone(dimmed_reference_histogram(reference, image[mask > 0]))

    def setUp(self):
        rng=np.random.default_rng(5671)
        self.image=rng.integers(0,256,(160,200,3),dtype=np.uint8)
        mask=np.zeros((160,200),np.uint8)
        cv2.ellipse(mask,(100,80),(36,57),0,0,360,255,-1)
        self.mask=mask
        self.reference=pack_reference(self.image,mask)
        region=self.reference.bbox
        points=rng.uniform(region[:2],np.asarray(region[:2])+region[2:],(30,2)).astype(np.float32)
        # Integer-valued RootSIFT descriptors are lossless in the wire format.
        desc=rng.integers(0,91,(30,128)).astype(np.float32)
        view=Features(points,desc,region)
        ys,xs=np.nonzero(mask)
        silhouette=(cv2.resize(mask[ys.min():ys.max()+1,xs.min():xs.max()+1],
                              (32,32),interpolation=cv2.INTER_NEAREST)>0).astype(np.uint8)
        self.target=Target([view]*5,True,[np.zeros((10,18),np.float32)]*5,
                           5,[silhouette]*5,[self.reference]*5)

    def test_detail_v5_roundtrip_is_native_exact_and_policy_stays_v5(self):
        content=self.target.encode()
        values=unpack(content)
        np.testing.assert_array_equal(values['format'],(1,2,5))
        self.assertEqual(len(values),2+9*5)
        loaded=Target.decode(content)
        self.assertEqual(loaded.registration_revision,5)
        self.assertTrue(loaded.spatial)
        self.assertEqual(loaded.algorithm,'sift')
        for old,new,reference in zip(self.target.views,loaded.views,loaded.reference_images,strict=True):
            np.testing.assert_array_equal(new.points,old.points)
            np.testing.assert_array_equal(new.descriptors,old.descriptors)
            for field in ('original_shape','crop_box','rgb','mask'):
                np.testing.assert_array_equal(getattr(reference,field),getattr(self.reference,field))
            image,mask,_=unpack_reference(reference)
            np.testing.assert_array_equal(image[mask>0],self.image[self.mask>0])
        for name,array in values.items():
            np.testing.assert_array_equal(unpack(loaded.encode())[name],array)

    def test_only_policy_field_differs_between_v4_and_v5_wire_layout(self):
        classic=replace(self.target,registration_revision=4)
        before,after=unpack(classic.encode()),unpack(self.target.encode())
        self.assertEqual(set(before),set(after))
        for name in before:
            if name!='format':np.testing.assert_array_equal(before[name],after[name])
        self.assertEqual(Target.decode(classic.encode()).registration_revision,4)

    def test_schema_v3_keeps_its_original_layout_and_reencodes_identically(self):
        old=replace(self.target,registration_revision=3,reference_images=[])
        content=old.encode();values=unpack(content)
        self.assertEqual(len(values),2+5*5)
        np.testing.assert_array_equal(values['format'],(1,2,3))
        decoded=Target.decode(content)
        self.assertEqual(decoded.registration_revision,3)
        self.assertEqual(decoded.reference_images,[])
        for name,value in values.items():np.testing.assert_array_equal(unpack(decoded.encode())[name],value)

    def test_unknown_policy_or_algorithm_never_falls_back_to_classic(self):
        content=self.target.encode()
        for version in ((1,2,7),(1,3,5),(2,2,5),(1,1,5),(1,2,255)):
            values=unpack(content);values['format']=np.asarray(version,np.uint8)
            with self.subTest(version=version),self.assertRaises(ValueError):
                Target.decode(pack(values))
        with self.assertRaises(ValueError):replace(self.target,registration_revision=7).encode()

    def test_whole_body_prompt_survives_roundtrip_without_changing_older_policies(self):
        for revision, segmenter in ((5,capture.segment_detail),(6,capture.segment_with_context)):
            target=Target.decode(replace(self.target,registration_revision=revision).encode())
            self.assertEqual(target.registration_revision,revision)
            self.assertIs(Verification(target).primary.segmenter,segmenter)

    def test_body_prompt_preserves_an_explicit_custom_region(self):
        image=np.zeros((120,160,3),np.uint8)
        region=(.15,.23,.42,.38)
        with patch.object(capture,'segment_detail') as segment:
            capture.segment_with_context(image,region,prior=None)
            segment.assert_called_once_with(image,region,None)

    def test_detail_requires_five_complete_native_root_views(self):
        for value in (
            replace(self.target,reference_images=[]),
            replace(self.target,reference_images=self.target.reference_images[:-1]),
            replace(self.target,silhouettes=[]),
            replace(self.target,views=self.target.views[:4],colors=self.target.colors[:4],
                    silhouettes=self.target.silhouettes[:4],reference_images=self.target.reference_images[:4]),
        ):
            with self.subTest(views=len(value.views),refs=len(value.reference_images)),self.assertRaises(ValueError):
                value.encode()
        values=unpack(self.target.encode());del values['ref_mask0']
        with self.assertRaises(ValueError):Target.decode(pack(values))

    def test_detail_keeps_maximum_nine_views(self):
        nine=replace(self.target,views=self.target.views+[self.target.views[0]]*4,
                     colors=self.target.colors+[self.target.colors[0]]*4,
                     silhouettes=self.target.silhouettes+[self.target.silhouettes[0]]*4,
                     reference_images=self.target.reference_images+[self.reference]*4)
        self.assertEqual(len(Target.decode(nine.encode()).views),9)
        ten=replace(nine,views=nine.views+[nine.views[0]],colors=nine.colors+[nine.colors[0]],
                    silhouettes=nine.silhouettes+[nine.silhouettes[0]],reference_images=nine.reference_images+[self.reference])
        with self.assertRaises(ValueError):ten.encode()

    def test_detail_native_reference_cannot_disagree_with_root_region_or_mask(self):
        content=self.target.encode()
        for mode in ('root_region','root_silhouette','mask_nonbinary','mask_empty','crop_box'):
            values=unpack(content)
            if mode=='root_region':values['region0'][0]+=.02
            elif mode=='root_silhouette':values['silhouette0'][0,0]=1-values['silhouette0'][0,0]
            elif mode=='mask_nonbinary':values['ref_mask0'][0,0]=2
            elif mode=='mask_empty':values['ref_mask0'][:]=0
            else:values['ref_box0'][0]-=1
            with self.subTest(mode=mode),self.assertRaises(ValueError):Target.decode(pack(values))

    def test_encoded_and_inflated_limits_precede_numpy_loading(self):
        self.assertEqual(capture.MAX_ARTIFACT_SIZE,4_500_000)
        self.assertEqual(capture.MAX_INFLATED_ARTIFACT_SIZE,20_000_000)
        with patch('numpy.load',side_effect=AssertionError('oversized early allocation')):
            with self.assertRaises(ValueError):Target.decode(b'X'*(capture.MAX_ARTIFACT_SIZE+1))
        stream=BytesIO()
        with ZipFile(stream,'w',compression=ZIP_DEFLATED) as archive:
            archive.writestr('spatial.npy',b'X'*(capture.MAX_INFLATED_ARTIFACT_SIZE+1))
        with patch('numpy.load',side_effect=AssertionError('inflated early allocation')):
            with self.assertRaises(ValueError):Target.decode(stream.getvalue())

    def test_untrusted_native_headers_and_duplicates_fail_before_numpy_load(self):
        content=self.target.encode()
        for shape,dtype in (((721,20,3),'|u1'),((4,4,3),'|O')):
            header=BytesIO()
            np.lib.format.write_array_header_1_0(header,{'descr':dtype,'fortran_order':False,'shape':shape})
            bad=replace_member(content,'ref_rgb0.npy',header.getvalue())
            with self.subTest(shape=shape,dtype=dtype),patch('numpy.load',side_effect=AssertionError('unsafe native load')):
                with self.assertRaises(ValueError):Target.decode(bad)
        with ZipFile(BytesIO(content)) as old:member=old.read('ref_shape0.npy')
        duplicate=replace_member(content,'ref_shape0.npy',member,duplicate=True)
        with patch('numpy.load',side_effect=AssertionError('duplicate early load')):
            with self.assertRaises(ValueError):Target.decode(duplicate)

    def test_capture_profile_is_preserved_by_native_roundtrip(self):
        for revision,profile in ((4,'whole-object-v4'),(5,'framed-detail-v5')):
            with self.subTest(revision=revision):
                target=replace(self.target,registration_revision=revision)
                self.assertEqual(target.capture_profile,profile)
                self.assertEqual(Target.decode(target.encode()).capture_profile,profile)

    def test_factory_injects_detail_policy_in_both_lanes_without_loading_models(self):
        detail_segment=lambda *args,**kwargs:None
        detail_spatial=lambda *args,**kwargs:{'spatial':False}
        with patch.object(capture,'segment_detail',detail_segment), \
                patch.object(capture,'foreground_nonplanarity_detail',detail_spatial), \
                patch('learned_identity.get_matcher',side_effect=AssertionError('constructor loaded model')):
            state=Verification(Target.decode(self.target.encode()))
        self.assertEqual(type(state).__name__,'FusionVerification')
        for lane in (state.primary,state.secondary):
            self.assertIs(lane.segmenter,detail_segment)
            self.assertIs(lane.spatial_checker,detail_spatial)
        self.assertIsNone(state.provider.model)
        self.assertIsNone(state.provider.references)
        self.assertFalse(state.ready)

    def test_detail_and_classic_target_policies_cannot_change_each_other(self):
        detail_segment=lambda *args,**kwargs:None
        detail_spatial=lambda *args,**kwargs:{'spatial':False}
        with patch.object(capture,'segment_detail',detail_segment), \
                patch.object(capture,'foreground_nonplanarity_detail',detail_spatial):
            detail=Verification(Target.decode(self.target.encode()))
            classic=Verification(Target.decode(replace(self.target,registration_revision=4).encode()))
            old=Verification(Target.decode(replace(self.target,registration_revision=3,reference_images=[]).encode()))
        self.assertEqual(type(old).__name__,'ObjectVerification')
        for lane in (classic.primary,classic.secondary,old):
            self.assertIsNone(lane.segmenter)
            self.assertIsNone(lane.spatial_checker)
        for lane in (detail.primary,detail.secondary):
            self.assertIs(lane.segmenter,detail_segment)
            self.assertIs(lane.spatial_checker,detail_spatial)

    def test_injected_segmentation_is_used_and_classic_global_mock_is_preserved(self):
        from object_capture import ObjectVerification
        empty=SimpleNamespace(mask=np.zeros((160,200),np.uint8),bbox=None)
        frame=SimpleNamespace(jpeg=lambda:b'not-submission-evidence',quality=lambda:'blur')
        for injected in (False,True):
            with self.subTest(injected=injected), \
                    patch('object_capture.segment',return_value=empty) as classic, \
                    patch('object_capture.describe_object',return_value=frame):
                from unittest.mock import Mock
                custom=Mock(return_value=empty)
                state=ObjectVerification(self.target,capture.Guide,capture.Outcome,
                                         segmenter=custom if injected else None)
                self.assertFalse(state.observe(self.image,0).ready)
                if injected:
                    custom.assert_called_once()
                    classic.assert_not_called()
                else:
                    classic.assert_called_once()
                    custom.assert_not_called()

    def test_spatial_strategy_is_used_after_identity_without_global_replacement(self):
        from object_capture import ObjectVerification
        from unittest.mock import Mock
        region=self.reference.bbox
        segmentation=SimpleNamespace(mask=self.mask,bbox=region)
        images=[self.image,np.roll(self.image,3,axis=1)]
        frames=[SimpleNamespace(image=image,gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY),
                    mask=self.mask,features=self.target.views[0],extra_features=None,
                    jpeg=lambda:b'controlled-unit-frame',quality=lambda:'clear') for image in images]
        match=Match(inliers=25,pairs=27,ratio=.93,coverage=.5,error=.001,
                    region=region,supported_cells=4,matrix=np.eye(3))
        self.assertTrue(match.confirmed)
        custom=Mock(return_value={'spatial':False})
        state=ObjectVerification(self.target,capture.Guide,capture.Outcome,
                                 segmenter=lambda *args,**kwargs:segmentation,spatial_checker=custom)
        with patch('object_capture.describe_object',side_effect=frames), \
                patch('object_capture.compare_objects',return_value=match), \
                patch('object_capture.silhouette_agreement',return_value=1.), \
                patch('object_capture.object_color_signature',return_value=np.zeros((10,18),np.float32)), \
                patch('object_capture.object_spatial_metrics',return_value={'spatial':False}), \
                patch('object_capture.foreground_nonplanarity',side_effect=AssertionError('global checker used')):
            state.observe(images[0],0)
            self.assertFalse(state.observe(images[1],.4).ready)
        custom.assert_called_once()
        for actual,expected in zip(custom.call_args.args,(frames[0].image,self.mask,frames[1].image,self.mask),strict=True):
            np.testing.assert_array_equal(actual,expected)
        self.assertNotEqual(state.finish().status,'approved')


if __name__=='__main__':unittest.main()
