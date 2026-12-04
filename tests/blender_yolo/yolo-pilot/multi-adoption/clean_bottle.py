"""Use the same real central glass bottle selected for the frozen corrected RGB."""
import bmesh
import numpy as np
import bpy
from inspect_assets import components


def isolate(glass):
    retained=[(i,idx) for i,(n,lo,hi,idx) in enumerate(components(glass))
              if lo[0]>-.024 and hi[0]<.024 and lo[1]>.043 and hi[1]<.089]
    assert [i for i,_ in retained]==[1,5,13,14,15,20,23,26]
    keep=set(np.concatenate([indices for _,indices in retained]).tolist())
    bm=bmesh.new()
    bm.from_mesh(glass.data)
    bmesh.ops.delete(bm,geom=[v for v in bm.verts if v.index not in keep],context='VERTS')
    bm.to_mesh(glass.data)
    bm.free()
    glass.data.update()
    bpy.context.view_layer.update()
    return len(keep)
