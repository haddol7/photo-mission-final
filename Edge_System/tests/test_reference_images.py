"""Native pixel preservation and bounded NPY validation, no model/API calls."""
from dataclasses import replace
from io import BytesIO
import struct
import unittest
from unittest.mock import patch
import warnings
from zipfile import ZipFile

import cv2
import numpy as np

from reference_images import (ReferenceImage,pack_reference,unpack_reference,reference_arrays,
                              reference_from_arrays,validate_reference_archive,reference_names,
                              chromatic_mass)


def archive_bytes(arrays):
    output=BytesIO()
    np.savez_compressed(output,**arrays)
    return output.getvalue()


def replace_member(content,name,payload,duplicate=False):
    output=BytesIO()
    with ZipFile(BytesIO(content)) as old,ZipFile(output,'w') as new:
        for member in old.infolist():
            new.writestr(member.filename,payload if member.filename==name else old.read(member))
        if duplicate:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore',UserWarning)
                new.writestr(name,payload)
    return output.getvalue()


def encoded_header(descr,shape):
    output=BytesIO()
    np.lib.format.write_array_header_1_0(output,{'descr':descr,'fortran_order':False,'shape':shape})
    return output.getvalue()


def actor_rgb_input(image,mask,bbox,longside=512):
    h,w=image.shape[:2]
    x,y,bw,bh=bbox
    x0,y0=max(0,int(x*w)-5),max(0,int(y*h)-5)
    x1,y1=min(w,int(np.ceil((x+bw)*w))+5),min(h,int(np.ceil((y+bh)*h))+5)
    crop=image[y0:y1,x0:x1].copy()
    selected=mask[y0:y1,x0:x1]
    neutral=np.median(crop[selected>0],axis=0).astype(np.uint8)
    crop[selected==0]=neutral
    scale=longside/max(crop.shape[:2])
    size=(max(16,round(crop.shape[1]*scale)),max(16,round(crop.shape[0]*scale)))
    crop=cv2.resize(crop,size,interpolation=cv2.INTER_CUBIC)
    local=cv2.erode(cv2.resize(selected,size,interpolation=cv2.INTER_NEAREST),np.ones((3,3),np.uint8))
    crop[local==0]=neutral
    return cv2.cvtColor(crop,cv2.COLOR_BGR2RGB),local


class ReferenceImageTests(unittest.TestCase):
    def setUp(self):
        self.image=np.random.default_rng(5671).integers(0,256,(140,180,3),dtype=np.uint8)
        self.mask=np.zeros(self.image.shape[:2],np.uint8)
        cv2.ellipse(self.mask,(90,70),(23,49),10,0,360,255,-1)
        self.mask[64:70,90:96]=0
        ys,xs=np.nonzero(self.mask)
        self.bbox=(xs.min()/180,ys.min()/140,(xs.max()-xs.min()+1)/180,(ys.max()-ys.min()+1)/140)
        self.reference=pack_reference(self.image,self.mask,self.bbox)

    def test_native_foreground_roundtrip_and_border_crop(self):
        for image,mask in ((self.image,self.mask),(self.image[:80,:100],self.mask[:80,:100])):
            with self.subTest(shape=image.shape):
                reference=pack_reference(image,mask)
                restored,restored_mask,bbox=unpack_reference(reference)
                np.testing.assert_array_equal(restored_mask,mask)
                np.testing.assert_array_equal(restored[mask>0],image[mask>0])
                neutral=np.median(image[mask>0],axis=0).astype(np.uint8)
                self.assertTrue(np.all(restored[mask==0]==neutral))
                x0,y0,x1,y1=reference.crop_box
                self.assertEqual(reference.rgb.shape,(y1-y0,x1-x0,3))
                np.testing.assert_array_equal(reference.rgb[reference.mask>0],image[y0:y1,x0:x1][:,:,::-1][reference.mask>0])

    def test_array_archive_roundtrip_and_header_validation(self):
        content=archive_bytes(reference_arrays(self.reference,2))
        with ZipFile(BytesIO(content)) as archive:
            headers=validate_reference_archive(archive,2)
            self.assertEqual(len(headers),4)
        with np.load(BytesIO(content),allow_pickle=False) as arrays:
            restored=reference_from_arrays(arrays,2)
        for field in ('original_shape','crop_box','rgb','mask'):
            np.testing.assert_array_equal(getattr(restored,field),getattr(self.reference,field))

    def test_model_input_preparation_is_identical(self):
        restored,mask,bbox=unpack_reference(self.reference)
        first,firstmask=actor_rgb_input(self.image,self.mask,self.bbox)
        second,secondmask=actor_rgb_input(restored,mask,bbox)
        np.testing.assert_array_equal(first,second)
        np.testing.assert_array_equal(firstmask,secondmask)

    def test_invalid_array_shapes_types_and_values_rejected(self):
        bad=[{'original_shape':self.reference.original_shape.astype(np.int64)},
             {'crop_box':self.reference.crop_box.astype(np.float32)},
             {'rgb':self.reference.rgb.astype(np.float32)},
             {'rgb':self.reference.rgb[:,:,0]},
             {'mask':self.reference.mask.astype(bool)},
             {'mask':np.zeros_like(self.reference.mask)},
             {'mask':np.full_like(self.reference.mask,2)}]
        altered=self.reference.rgb.copy()
        altered[self.reference.mask==0]=[0,0,0]
        bad.append({'rgb':altered})
        for fields in bad:
            with self.subTest(fields=list(fields)):
                with self.assertRaises(ValueError):
                    replace(self.reference,**fields)

    def test_bbox_and_size_limits_and_no_silent_downsample(self):
        for bbox in ((0.,0.,1.,1.),(.5,.5,.8,.1),(float('nan'),.1,.1,.1)):
            with self.subTest(bbox=bbox),self.assertRaises(ValueError):
                pack_reference(self.image,self.mask,bbox)
        image=np.zeros((721,20,3),np.uint8)
        mask=np.full((721,20),255,np.uint8)
        with self.assertRaisesRegex(ValueError,'720px'):
            pack_reference(image,mask)
        for shape in ([4097,1],[2001,2000]):
            with self.subTest(shape=shape),self.assertRaises(ValueError):
                replace(self.reference,original_shape=np.asarray(shape,np.int32))
        for box in ([-1,0,50,100],[0,0,181,100],[0,0,0,100]):
            with self.subTest(box=box),self.assertRaises(ValueError):
                replace(self.reference,crop_box=np.asarray(box,np.int32))

    def test_static_header_rejects_huge_object_and_oversized_header(self):
        content=archive_bytes(reference_arrays(self.reference,0))
        bad=[encoded_header('|u1',(2**40,2,3)),encoded_header('|O',(10,10,3)),
             b'\x93NUMPY\x02\x00'+struct.pack('<I',2**30)]
        for payload in bad:
            malformed=replace_member(content,'ref_rgb0.npy',payload)
            with self.subTest(payload=payload[:12]),ZipFile(BytesIO(malformed)) as archive:
                with patch('numpy.load',side_effect=AssertionError('np.load must not execute before headers validate')):
                    with self.assertRaises(ValueError):
                        validate_reference_archive(archive,0)

    def test_header_cross_array_metadata_and_duplicate_member_rejected(self):
        arrays=reference_arrays(self.reference,0)
        arrays['ref_box0']=arrays['ref_box0'].copy()
        arrays['ref_box0'][2]-=1
        malformed=archive_bytes(arrays)
        with ZipFile(BytesIO(malformed)) as archive,self.assertRaises(ValueError):
            validate_reference_archive(archive,0)
        content=archive_bytes(reference_arrays(self.reference,0))
        with ZipFile(BytesIO(content)) as archive:
            payload=archive.read('ref_shape0.npy')
        malformed=replace_member(content,'ref_shape0.npy',payload,duplicate=True)
        with ZipFile(BytesIO(malformed)) as archive,self.assertRaises(ValueError):
            validate_reference_archive(archive,0)

    def test_chromatic_mass_is_foreground_only(self):
        image=np.full((10,10,3),100,np.uint8)
        mask=np.zeros((10,10),np.uint8)
        mask[:5]=255
        image[:1]=[0,0,255]
        self.assertAlmostEqual(chromatic_mass(image,mask),.2)
        image[mask==0]=[0,255,0]
        self.assertAlmostEqual(chromatic_mass(image,mask),.2)
        self.assertEqual(chromatic_mass(image,np.zeros_like(mask)),0.)
        with self.assertRaises(ValueError):
            chromatic_mass(image,np.full_like(mask,2))


if __name__=='__main__':
    unittest.main()
