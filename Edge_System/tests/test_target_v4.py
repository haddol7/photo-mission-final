"""Shipped revision-4 storage contracts; no inference, downloads or training."""
from dataclasses import replace
from io import BytesIO
import os
import tempfile
import unittest
from unittest.mock import patch
import warnings
from zipfile import ZipFile,ZIP_DEFLATED

import cv2
import numpy as np

import capture
from capture import Target,Verification
from matching import Features
from reference_images import pack_reference,unpack_reference


def arrays(content):
    with np.load(BytesIO(content),allow_pickle=False) as archive:
        return {name:archive[name].copy() for name in archive.files}


def pack(values):
    output=BytesIO()
    np.savez_compressed(output,**values)
    return output.getvalue()


def change_member(content,name,payload,duplicate=False):
    output=BytesIO()
    with ZipFile(BytesIO(content)) as old,ZipFile(output,'w') as new:
        for member in old.infolist():
            new.writestr(member.filename,payload if member.filename==name else old.read(member))
        if duplicate:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore',UserWarning)
                new.writestr(name,payload)
    return output.getvalue()


class TargetV4Tests(unittest.TestCase):
    def setUp(self):
        rng=np.random.default_rng(5671)
        self.image=rng.integers(0,256,(160,200,3),dtype=np.uint8)
        self.mask=np.zeros((160,200),np.uint8)
        cv2.ellipse(self.mask,(100,80),(36,57),0,0,360,255,-1)
        self.reference=pack_reference(self.image,self.mask)
        region=self.reference.bbox
        points=rng.uniform(region[:2],np.asarray(region[:2])+region[2:],(30,2)).astype(np.float32)
        desc=rng.integers(0,90,(30,128)).astype(np.float32)
        self.view=Features(points,desc,region)
        ys,xs=np.nonzero(self.mask)
        silhouette=(cv2.resize(self.mask[ys.min():ys.max()+1,xs.min():xs.max()+1],(32,32),interpolation=cv2.INTER_NEAREST)>0).astype(np.uint8)
        self.current=Target([self.view]*5,False,[np.zeros((10,18),np.float32)]*5,4,[silhouette]*5,[self.reference]*5)

    def test_revision4_roundtrip_preserves_root_and_native_pixels(self):
        encoded=self.current.encode()
        stored=arrays(encoded)
        self.assertEqual(tuple(stored['format']),(1,2,4))
        self.assertEqual(len(stored),2+9*5)
        restored=Target.decode(encoded)
        self.assertEqual(restored.registration_revision,4)
        self.assertEqual(len(restored.reference_images),5)
        self.assertEqual(restored.algorithm,'sift')
        for source,loaded,ref in zip(self.current.views,restored.views,restored.reference_images):
            np.testing.assert_array_equal(source.points,loaded.points)
            np.testing.assert_array_equal(source.descriptors,loaded.descriptors)
            image,mask,_=unpack_reference(ref)
            np.testing.assert_array_equal(image[mask>0],self.image[self.mask>0])
        again=Target.decode(restored.encode())
        np.testing.assert_array_equal(again.reference_images[0].rgb,self.reference.rgb)

    def test_old_formats_keep_restore_and_review_policies(self):
        legacy=Target([self.view]*2,False)
        binary_view=Features(self.view.points,np.zeros((30,61),np.uint8),self.view.region)
        binary=Target([binary_view]*5,False,self.current.colors,2)
        previous=replace(self.current,registration_revision=3,reference_images=[])
        for original in (legacy,binary,previous):
            with self.subTest(revision=original.registration_revision):
                loaded=Target.decode(original.encode())
                self.assertEqual(loaded.registration_revision,original.registration_revision)
                self.assertEqual(loaded.reference_images,[])
                np.testing.assert_array_equal(loaded.views[0].descriptors,original.views[0].descriptors)
                if loaded.registration_revision<3:
                    self.assertEqual(Verification(loaded).finish().status,'review')
                else:
                    self.assertEqual(type(Verification(loaded)).__name__,'ObjectVerification')

    def test_revision4_requires_all_reference_views_and_root_silhouettes(self):
        cases=[replace(self.current,reference_images=[]),
               replace(self.current,reference_images=self.current.reference_images[:-1]),
               replace(self.current,silhouettes=[]),
               replace(self.current,views=self.current.views[:4],colors=self.current.colors[:4],
                       silhouettes=self.current.silhouettes[:4],reference_images=self.current.reference_images[:4]),
               replace(self.current,registration_revision=3)]
        for target in cases:
            with self.subTest(revision=target.registration_revision,images=len(target.reference_images)),self.assertRaises(ValueError):
                target.encode()
        bad=arrays(self.current.encode());del bad['ref_mask0']
        with self.assertRaises(ValueError):
            Target.decode(pack(bad))

    def test_native_headers_fail_before_numpy_load(self):
        content=self.current.encode()
        header=BytesIO()
        np.lib.format.write_array_header_1_0(header,{'descr':'|u1','fortran_order':False,'shape':(2**40,2,3)})
        bad=change_member(content,'ref_rgb0.npy',header.getvalue())
        with patch('numpy.load',side_effect=AssertionError('unsafe early np.load')):
            with self.assertRaises(ValueError):
                Target.decode(bad)
        header=BytesIO()
        np.lib.format.write_array_header_1_0(header,{'descr':'|O','fortran_order':False,'shape':(4,4,3)})
        bad=change_member(content,'ref_rgb0.npy',header.getvalue())
        with patch('numpy.load',side_effect=AssertionError('unsafe object load')):
            with self.assertRaises(ValueError):
                Target.decode(bad)

    def test_duplicate_and_malformed_native_values_are_rejected(self):
        content=self.current.encode()
        with ZipFile(BytesIO(content)) as archive:
            payload=archive.read('ref_shape0.npy')
        with self.assertRaises(ValueError):
            Target.decode(change_member(content,'ref_shape0.npy',payload,True))
        for mode in ('empty_mask','nonbinary_mask','wrong_box','wrong_rgb_type'):
            bad=arrays(content)
            if mode=='empty_mask':bad['ref_mask0'][:]=0
            elif mode=='nonbinary_mask':bad['ref_mask0'][0,0]=2
            elif mode=='wrong_box':bad['ref_box0'][0]-=1
            else:bad['ref_rgb0']=bad['ref_rgb0'].astype(np.float32)
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                Target.decode(pack(bad))

    def test_reference_and_root_geometry_cannot_disagree(self):
        for mode in ('region','silhouette'):
            bad=arrays(self.current.encode())
            if mode=='region':bad['region0'][0]+=.01
            else:bad['silhouette0'][0,0]=1-bad['silhouette0'][0,0]
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                Target.decode(pack(bad))

    def test_global_size_limits_apply_before_array_allocation(self):
        with self.assertRaises(ValueError):
            Target.decode(b'X'*(capture.MAX_ARTIFACT_SIZE+1))
        output=BytesIO()
        with ZipFile(output,'w',compression=ZIP_DEFLATED) as archive:
            archive.writestr('padding',b'X'*(capture.MAX_INFLATED_ARTIFACT_SIZE+1))
        with patch('numpy.load',side_effect=AssertionError('unsafe oversized load')):
            with self.assertRaises(ValueError):
                Target.decode(output.getvalue())

    def test_fusion_constructor_does_not_load_learned_weights(self):
        target=Target.decode(self.current.encode())
        from pathlib import Path
        temporary=self.enterContext(tempfile.TemporaryDirectory(prefix='native-reference-no-models-'))
        missing=Path(temporary)/'nonexistent-learned-runtime'
        with patch.dict(os.environ,{'PHOTO_MISSION_LEARNED_HOME':str(missing)}):
            state=Verification(target)
        self.assertEqual(type(state).__name__,'FusionVerification')
        self.assertIsNone(state.provider.model)
        self.assertIsNone(state.provider.references)
        self.assertFalse(missing.exists())


if __name__=='__main__':
    unittest.main()
