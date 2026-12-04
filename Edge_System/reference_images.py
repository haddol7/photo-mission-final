"""Bounded native-pixel foreground reference images, independent of Target.

Public image inputs follow OpenCV BGR convention. Serialized ``ref_rgbN`` is
actual RGB. No training, resizing, image compression, pickle or GT mask occurs.
Only SAM-derived masks should be passed by the production caller.
"""

import ast
from dataclasses import dataclass
import math

import cv2
import numpy as np


PADDING = 5
MAX_CROP_SIDE = 720
MAX_IMAGE_SIDE = 4096
MAX_IMAGE_PIXELS = 4_000_000
MAX_HEADER_BYTES = 4096
PREFIXES = ('ref_shape', 'ref_box', 'ref_rgb', 'ref_mask')


def _index(index):
    if type(index) is not int or index < 0 or index > 255:
        raise ValueError('Reference index must be an integer between 0 and 255')
    return index


def reference_names(index):
    index = _index(index)
    return tuple(f'{prefix}{index}' for prefix in PREFIXES)


def _image_shape(shape):
    if not isinstance(shape,np.ndarray) or shape.dtype != np.int32 or shape.shape != (2,):
        raise ValueError('Reference original_shape must be int32[2]')
    h,w = map(int,shape)
    if min(h,w) < 1 or max(h,w) > MAX_IMAGE_SIDE or h*w > MAX_IMAGE_PIXELS:
        raise ValueError('Reference source image exceeds its dimension/pixel limit')
    return h,w


def _box_values(box,shape):
    h,w = _image_shape(shape)
    if not isinstance(box,np.ndarray) or box.dtype != np.int32 or box.shape != (4,):
        raise ValueError('Reference crop_box must be int32[4]')
    x0,y0,x1,y1 = map(int,box)
    if not 0<=x0<x1<=w or not 0<=y0<y1<=h:
        raise ValueError('Reference crop_box is empty or outside original image')
    if max(x1-x0,y1-y0)>MAX_CROP_SIDE:
        raise ValueError('Native reference crop exceeds 720px; recapture instead of silently resizing')
    return x0,y0,x1,y1


def _mask_bounds(mask):
    ys,xs = np.nonzero(mask)
    if not len(xs):
        raise ValueError('Foreground reference mask must be nonempty')
    return int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1)


@dataclass(frozen=True)
class ReferenceImage:
    original_shape: np.ndarray
    crop_box: np.ndarray
    rgb: np.ndarray
    mask: np.ndarray

    def __post_init__(self):
        validate_reference(self)

    @property
    def bbox(self):
        h,w = _image_shape(self.original_shape)
        x0,y0,_,_ = _box_values(self.crop_box,self.original_shape)
        xa,ya,xb,yb = _mask_bounds(self.mask)
        return (x0+xa)/w,(y0+ya)/h,(xb-xa)/w,(yb-ya)/h


def validate_reference(reference):
    h,w = _image_shape(reference.original_shape)
    x0,y0,x1,y1 = _box_values(reference.crop_box,reference.original_shape)
    if (not isinstance(reference.rgb,np.ndarray) or reference.rgb.dtype!=np.uint8
            or reference.rgb.shape!=(y1-y0,x1-x0,3)):
        raise ValueError('Reference RGB shape/type does not agree with crop_box')
    if (not isinstance(reference.mask,np.ndarray) or reference.mask.dtype!=np.uint8
            or reference.mask.shape!=(y1-y0,x1-x0)
            or np.any(reference.mask>1)):
        raise ValueError('Stored foreground mask must be uint8 0/1 matching crop_box')
    xa,ya,xb,yb = _mask_bounds(reference.mask)
    expected = (max(0,x0+xa-PADDING),max(0,y0+ya-PADDING),
                min(w,x0+xb+PADDING),min(h,y0+yb+PADDING))
    if (x0,y0,x1,y1)!=expected:
        raise ValueError('Crop must be the native mask bounding box plus clipped five-pixel padding')
    selected = reference.mask>0
    neutral = np.median(reference.rgb[selected],axis=0).astype(np.uint8)
    if np.any(reference.rgb[~selected]!=neutral):
        raise ValueError('Background RGB must be replaced by foreground median before storage')
    return reference


def pack_reference(image_bgr,mask,bbox=None):
    if (not isinstance(image_bgr,np.ndarray) or image_bgr.dtype!=np.uint8
            or image_bgr.ndim!=3 or image_bgr.shape[2]!=3):
        raise ValueError('Reference image must be native BGR uint8 HxWx3')
    h,w=image_bgr.shape[:2]
    if min(h,w)<1 or max(h,w)>MAX_IMAGE_SIDE or h*w>MAX_IMAGE_PIXELS:
        raise ValueError('Reference source image exceeds its dimension/pixel limit')
    shape=np.asarray([h,w],np.int32)
    _image_shape(shape)
    if not isinstance(mask,np.ndarray) or mask.dtype!=np.uint8 or mask.shape!=(h,w):
        raise ValueError('Input foreground mask must be uint8 HxW')
    unique=np.unique(mask)
    if not (np.isin(unique,[0,1]).all() or np.isin(unique,[0,255]).all()):
        raise ValueError('Input foreground mask must use 0/1 or 0/255')
    xa,ya,xb,yb = _mask_bounds(mask)
    if bbox is not None:
        try:
            values=tuple(float(value) for value in bbox)
        except (TypeError,ValueError,OverflowError) as error:
            raise ValueError('Reference bbox must have four finite normalized values') from error
        if (len(values)!=4 or not np.isfinite(values).all() or min(values[:2])<0
                or min(values[2:])<=0 or values[0]+values[2]>1.0000001
                or values[1]+values[3]>1.0000001):
            raise ValueError('Reference bbox is invalid or outside original image')
        x,y,bw,bh=values
        if (round(x*w),round(y*h),round((x+bw)*w),round((y+bh)*h)) != (xa,ya,xb,yb):
            raise ValueError('Reference bbox and foreground mask are inconsistent')
    box=np.asarray([max(0,xa-PADDING),max(0,ya-PADDING),
                    min(w,xb+PADDING),min(h,yb+PADDING)],np.int32)
    x0,y0,x1,y1=_box_values(box,shape)
    stored_mask=np.ascontiguousarray((mask[y0:y1,x0:x1]>0).astype(np.uint8))
    crop=image_bgr[y0:y1,x0:x1].copy()
    crop[stored_mask==0]=np.median(crop[stored_mask>0],axis=0).astype(np.uint8)
    rgb=cv2.cvtColor(crop,cv2.COLOR_BGR2RGB)
    return ReferenceImage(shape,box,np.ascontiguousarray(rgb),stored_mask)


def unpack_reference(reference):
    """Return original-sized neutral BGR, exact full uint8 mask255 and bbox."""
    validate_reference(reference)
    h,w=map(int,reference.original_shape)
    x0,y0,x1,y1=map(int,reference.crop_box)
    neutral=np.median(reference.rgb[reference.mask>0],axis=0).astype(np.uint8)
    canvas=np.empty((h,w,3),np.uint8)
    canvas[:]=neutral
    canvas[y0:y1,x0:x1]=reference.rgb
    full_mask=np.zeros((h,w),np.uint8)
    full_mask[y0:y1,x0:x1]=reference.mask*255
    return cv2.cvtColor(canvas,cv2.COLOR_RGB2BGR),full_mask,reference.bbox


def reference_arrays(reference,index):
    validate_reference(reference)
    return {name:np.ascontiguousarray(value).copy() for name,value in zip(reference_names(index),
            (reference.original_shape,reference.crop_box,reference.rgb,reference.mask))}


def reference_from_arrays(arrays,index):
    names=reference_names(index)
    try:
        values=[arrays[name].copy() for name in names]
    except (KeyError,AttributeError) as error:
        raise ValueError('Reference arrays are missing or invalid') from error
    return ReferenceImage(*values)


@dataclass(frozen=True)
class ReferenceHeader:
    shape: tuple
    dtype: np.dtype
    fortran_order: bool
    data_offset: int
    nbytes: int


def _field_from_name(name,index):
    normalized=name.removesuffix('.npy')
    names=reference_names(index)
    if normalized not in names:
        raise ValueError('Unexpected foreground reference member name')
    return PREFIXES[names.index(normalized)]


def validate_reference_header(name,shape,dtype,index=0):
    """Validate a parsed header without allocating or loading its pixel array."""
    field=_field_from_name(name,index)
    if not isinstance(shape,tuple) or any(type(value) is not int or value<0 for value in shape):
        raise ValueError('Reference NPY shape must contain bounded nonnegative integers')
    dtype=np.dtype(dtype)
    expected_dtype=np.dtype(np.int32 if field in ('ref_shape','ref_box') else np.uint8)
    if dtype!=expected_dtype or dtype.hasobject:
        raise ValueError('Invalid foreground reference dtype; object/pickle arrays are forbidden')
    if field=='ref_shape':
        valid=shape==(2,)
    elif field=='ref_box':
        valid=shape==(4,)
    elif field=='ref_rgb':
        valid=len(shape)==3 and shape[2]==3 and min(shape[:2])>=1 and max(shape[:2])<=MAX_CROP_SIDE
    else:
        valid=len(shape)==2 and min(shape)>=1 and max(shape)<=MAX_CROP_SIDE
    if not valid:
        raise ValueError('Foreground reference NPY shape exceeds its fixed bounds')
    return field


def _header(archive,member,index):
    field=_field_from_name(member.filename,index)
    max_data=16 if field=='ref_box' else 8 if field=='ref_shape' else MAX_CROP_SIDE**2*(3 if field=='ref_rgb' else 1)
    if member.file_size>max_data+MAX_HEADER_BYTES+12 or member.file_size<10:
        raise ValueError('Reference NPY member exceeds its permitted byte size')
    with archive.open(member) as stream:
        version=np.lib.format.read_magic(stream)
        length_width=2 if version==(1,0) else 4 if version==(2,0) else 0
        if not length_width:
            raise ValueError('Unsupported reference NPY version')
        encoded=stream.read(length_width)
        if len(encoded)!=length_width:
            raise ValueError('Truncated reference NPY header')
        length=int.from_bytes(encoded,'little')
        if not 0<length<=MAX_HEADER_BYTES:
            raise ValueError('Reference NPY header is too large')
        raw=stream.read(length)
        if len(raw)!=length:
            raise ValueError('Truncated reference NPY header')
        try:
            values=ast.literal_eval(raw.decode('latin1').strip())
        except (ValueError,SyntaxError,UnicodeError,RecursionError) as error:
            raise ValueError('Invalid reference NPY header') from error
        if not isinstance(values,dict) or set(values)!={'descr','fortran_order','shape'} or type(values['fortran_order']) is not bool:
            raise ValueError('Invalid reference NPY header fields')
        expected=np.dtype(np.int32 if field in ('ref_shape','ref_box') else np.uint8)
        if not isinstance(values['descr'],str) or values['descr']!=expected.str:
            raise ValueError('Reference NPY dtype encoding is not supported')
        validate_reference_header(member.filename,values['shape'],expected,index)
        nbytes=math.prod(values['shape'])*expected.itemsize
        if stream.tell()+nbytes!=member.file_size:
            raise ValueError('Reference NPY body length does not agree with header')
        header=ReferenceHeader(values['shape'],expected,values['fortran_order'],stream.tell(),nbytes)
    return header


def validate_reference_archive(archive,index):
    """Check four headers and cross-array metadata before ``np.load``.

    Only fixed-size 8/16-byte int32 metadata is read. RGB and mask bodies are
    untouched; after loading, ``reference_from_arrays`` checks mask values,
    nonemptiness, padding consistency and background neutralization.
    """
    names=reference_names(index)
    expected={name+'.npy' for name in names}
    members=[member for member in archive.infolist() if member.filename in expected]
    if len(members)!=4 or {member.filename for member in members}!=expected:
        raise ValueError('Reference archive has missing or duplicate members')
    headers={member.filename:_header(archive,member,index) for member in members}
    metadata=[]
    for name in names[:2]:
        header=headers[name+'.npy']
        with archive.open(name+'.npy') as stream:
            stream.read(header.data_offset)
            data=stream.read(header.nbytes)
        metadata.append(np.frombuffer(data,np.int32).copy())
    h,w=_image_shape(metadata[0])
    x0,y0,x1,y1=_box_values(metadata[1],metadata[0])
    if headers[names[2]+'.npy'].shape!=(y1-y0,x1-x0,3) or headers[names[3]+'.npy'].shape!=(y1-y0,x1-x0):
        raise ValueError('Reference NPY pixel shapes disagree with crop metadata')
    return headers


def chromatic_mass(image_bgr,mask):
    """Fraction of foreground with HSV saturation>=65 and value>=32."""
    if (not isinstance(image_bgr,np.ndarray) or image_bgr.dtype!=np.uint8
            or image_bgr.ndim!=3 or image_bgr.shape[2]!=3
            or not isinstance(mask,np.ndarray) or mask.dtype!=np.uint8
            or mask.shape!=image_bgr.shape[:2]):
        raise ValueError('Chromatic mass expects BGR uint8 and same-sized uint8 mask')
    if not (np.isin(mask,[0,1]).all() or np.isin(mask,[0,255]).all()):
        raise ValueError('Chromatic mask must be binary 0/1 or 0/255')
    selected=mask>0
    count=int(np.count_nonzero(selected))
    if not count:
        return 0.
    hsv=cv2.cvtColor(image_bgr,cv2.COLOR_BGR2HSV)
    return float(np.count_nonzero(selected & (hsv[:,:,1]>=65) & (hsv[:,:,2]>=32))/count)
