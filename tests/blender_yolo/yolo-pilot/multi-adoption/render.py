"""Frozen multi-object digital-twin test. No renderer pass is an inference input."""
import hashlib,json,math,os,struct,sys,tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy
import bmesh
import numpy as np
from mathutils import Matrix,Vector


out=Path(__file__).resolve().parent
audit=out.parents[1]
sys.path.insert(0,str(audit.parents[1]/'final_project/tests'))
import render_outdoor_scene as r
sys.path.insert(0,str(out))
from inspect_assets import components


def read(p): return json.loads(p.read_bytes())
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()


design_path=out/'design.json'
assert sha(design_path)=='2b7894814ed2fef5c64e75a5cf7aa255446612671fcc9426b15a6d0b644354f3'
design=read(design_path)
source=audit/'clutter/CokeCan'
cfg=read(source/'config.json')
parent=read(source/'solo.json')
bpy.ops.wm.open_mainfile(filepath=cfg['background'],load_ui=False,use_scripts=False)
scene=bpy.data.scenes[cfg['configuration']['scene_name']]
bpy.context.window.scene=scene
r.configure_cycles(scene,SimpleNamespace(**cfg['configuration']))
spec=cfg['target']
donor=Path(cfg['donor'])
second_donor=audit/'public-objects/public-models.blend'
lib,_=r.import_donor_objects(scene,donor,['Public_CokeCan','Public_CokeBottle','Public_iMacPro','Public_Pepsi'])
metal,_=r.import_donor_objects(scene,second_donor,['Public_WaterBottle'])
lib.update(metal)
# The downloaded CokeBottle glTF includes three tiny bottles and an entire
# product photography set baked into one mesh. Keep exactly the central bottle,
# which consists of a body, cap, and six attached surface pieces.
glass=lib['Public_CokeBottle']
cs=components(glass)
retained=[(i,indices) for i,(n,lo,hi,indices) in enumerate(cs)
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
objects={}
for name,(mesh,_,_) in design['instances'].items():
    base=lib[mesh]
    if base in objects.values():
        obj=base.copy()
        scene.collection.objects.link(obj)
    else:
        obj=base
    objects[name]=obj
for o in scene.objects:
    o.pass_index=0
for index,ob in enumerate(objects.values(),1):
    ob.pass_index=index
bpy.context.view_layer.update()
originals={ob.name:ob.matrix_world.copy() for ob in objects.values()}
target_height=r.bounds_for_objects([objects['target']])['dimensions'][2]
for n,ob in objects.items():
    if n in ('target','clone'): continue
    h=r.bounds_for_objects([ob])['dimensions'][2]
    ob.matrix_world=Matrix.Scale(target_height*design['instances'][n][2]/h,4) @ originals[ob.name]
    bpy.context.view_layer.update()
originals={ob.name:ob.matrix_world.copy() for ob in objects.values()}
spot=Vector(cfg['spot'])
pivot=spot+Vector((0,0,target_height*.5))
cam=bpy.data.objects.new('MultiObjectCamera',bpy.data.cameras.new('MultiObjectCamera'))
scene.collection.objects.link(cam)
scene.camera=cam
cam.data.sensor_width=36
cam.data.sensor_fit='HORIZONTAL'
cam.data.clip_start=.02
cam.data.clip_end=500
lamp=r.create_fixture_light(scene,spot)
state=r.illumination_state(scene)
front=next(t for t in cfg['tasks'] if t['key']=='day_front')['frames']
initial=Matrix(front[0]['original']['camera_matrix_world'])
right=initial.to_3x3() @ Vector((1,0,0));right.z=0;right.normalize()
toward=Vector((initial.translation.x-spot.x,initial.translation.y-spot.y,0));toward.normalize()

# Save the render result with all passes in addition to its ordinary RGB output.
# There is exactly one (uncompressed, single-part scanline) temporary EXR.
for view in scene.view_layers:
    view.use_pass_object_index=True
    view.update_render_passes()
print('INPUT_VIEW_LAYERS',[(v.name,v.use,v.use_pass_object_index) for v in scene.view_layers],flush=True)
stamp=hashlib.sha256((sha(design_path)+sha(Path(__file__))+sha(source/'config.json')).encode()).hexdigest()


def pass_pixels(path):
    if path.exists(): return np.load(path,allow_pickle=False)['index']
    settings=scene.render.image_settings
    with tempfile.TemporaryDirectory(prefix='multiview-index-') as tmp:
        exr=Path(tmp)/'render.exr'
        settings.file_format='OPEN_EXR_MULTILAYER'
        settings.color_depth='32'
        settings.exr_codec='NONE'
        bpy.data.images['Render Result'].save_render(str(exr),scene=scene)
        settings.file_format='PNG'
        settings.color_depth='8'
        settings.color_mode='RGB'
        data=exr.read_bytes()
    assert struct.unpack_from('<I',data)[0]==20000630
    i=8
    attrs={}
    while data[i]:
        n=data.index(b'\0',i); name=data[i:n]; i=n+1
        i=data.index(b'\0',i)+1
        size=struct.unpack_from('<I',data,i)[0];i+=4
        attrs[name]=data[i:i+size];i+=size
    assert attrs[b'compression']==b'\0'
    x0,y0,x1,y1=struct.unpack('<4i',attrs[b'dataWindow'])
    assert x0==y0==0
    w,h=x1+1,y1+1
    offsets=struct.unpack_from(f'<{h}Q',data,i+1)
    raw=attrs[b'channels'];p=0;before=0;skip=None
    while raw[p]:
        e=raw.index(b'\0',p);ch=raw[p:e];p=e+1
        typ,_,sx,sy=struct.unpack_from('<4I',raw,p);p+=16
        assert sx==sy==1
        if ch.endswith(b'.IndexOB.X'):
            assert typ==2
            skip=before
        before+=w*(2 if typ==1 else 4)
    assert skip is not None,raw
    ids=np.empty((h,w),np.uint8)
    for start in offsets:
        row,size=struct.unpack_from('<iI',data,start)
        assert size==before
        values=np.frombuffer(data,dtype='<f4',count=w,offset=start+8+skip)
        line=np.rint(values)
        assert np.max(np.abs(values-line))<.01 and line.max()<256
        ids[row]=line.astype(np.uint8)
    np.savez_compressed(path,index=ids)
    return ids


def visible(scene,cam,obj,ids):
    height,width=ids.shape
    raw=(ids==obj.pass_index)
    ys,xs=np.where(raw)
    pixels=int(xs.size)
    box=[int(xs.min())/width,int(ys.min())/height,(int(xs.max())+1)/width,(int(ys.max())+1)/height] if pixels else None
    # Isolated true silhouette sampled every six pixels by casting rays against
    # this object's evaluated mesh alone. Restrict iteration via the projected
    # eight-corner extent; that rectangular extent is never the visible mask.
    p=r.projected_bounds(scene,cam,[obj])
    den=num=0
    if p.get('in_front'):
        fx=cam.data.view_frame(scene=scene)
        left=min(a.x for a in fx);right=max(a.x for a in fx)
        low=min(a.y for a in fx);high=max(a.y for a in fx)
        z=fx[0].z
        local=obj.matrix_world.inverted() @ cam.matrix_world
        origin=local.translation
        lb=local.to_3x3()
        deps=bpy.context.evaluated_depsgraph_get()
        ev=obj.evaluated_get(deps)
        for y in range(3,height,6):
            v=(y+.5)/height
            if not p['y_top'][0]<=v<=p['y_top'][1]:continue
            yy=high-(high-low)*v
            for x in range(3,width,6):
                u=(x+.5)/width
                if not p['x'][0]<=u<=p['x'][1]: continue
                ray=lb @ Vector((left+(right-left)*u,yy,z))
                hit=ev.ray_cast(origin,ray)[0]
                if hit:
                    den+=1
                    num+=int(raw[y,x])
    return dict(visible_box=box,visible_pixels=pixels,visible_image_fraction=round(pixels/(height*width),7),
                visible_sample_count=num,isolated_sample_count=den,visibility_fraction=round(num/den,5) if den else None)


queries=[]
for key,kind,light,yaw,layout in design['queries']:
    for n,ob in objects.items():
        ob.hide_render=n not in layout
        if n not in layout:continue
        lateral,depth=layout[n]
        ob.matrix_world=originals[ob.name].copy()
        bpy.context.view_layer.update()
        yaw_object=90 if n=='screen' else spec['fixture_yaw_deg']
        r.set_fixture([ob],originals,spot+target_height*(right*lateral+toward*depth),yaw_object)
    take=next(t for t in cfg['tasks'] if t['key']==('day_front' if light=='day' else 'night_front'))
    rotate=Matrix.Translation(pivot) @ Matrix.Rotation(math.radians(yaw),4,'Z') @ Matrix.Translation(-pivot)
    frames=[]
    for i,step in enumerate(take['frames']):
        ref=step['original']
        matrix=Matrix(ref['camera_matrix_world'])
        matrix.translation=pivot+1.65*(matrix.translation-pivot)
        cam.matrix_world=rotate @ matrix
        cam.data.lens=ref['camera_pose']['lens_mm']
        r.apply_illumination(scene,state,cfg['lighting'][light],lamp)
        bpy.context.view_layer.update()
        d=out/'verified-rgb'/key
        d.mkdir(parents=True,exist_ok=True)
        dest=d/f'{i:03}.png'
        maskpath=d/f'{i:03}-index.npz'
        f=r.render_png(scene,dest,stamp)
        ids=pass_pixels(maskpath)
        assert set(np.unique(ids)).issubset({0,*[objects[n].pass_index for n in layout]})
        instances=[]
        for n in layout:
            ob=objects[n]; mesh,coco,_=design['instances'][n]
            strict_class=None if n=='screen' else coco
            instances.append(dict(id=n,mesh=mesh,coco_class=strict_class,coco=strict_class,pass_index=ob.pass_index,
                                  coco_proxy='tv' if n=='screen' else None,**visible(scene,cam,ob,ids)))
        f.update(path=str(dest.relative_to(out)),timestamp=ref['timestamp'],instances=instances,
                 index_mask_path=str(maskpath.relative_to(out)),index_sha256=sha(maskpath))
        frames.append(f)
    target='target' if 'target' in layout else None
    queries.append(dict(id=key,label='same_instance' if target else 'target_absent',scene_kind=kind,condition=kind,
                        lighting=light,target_id=target,target_instance_id=target,frames=frames))
    print('FIXTURE',key,[(o['id'],o['visible_pixels'],o['visibility_fraction']) for o in frames[0]['instances']],flush=True)
refs=[dict(f,path=os.path.relpath(source/f['path'],out)) for f in parent['targets'][0]['registration']]
manifest=dict(render_complete=True,configuration_sha256=stamp,design_sha256=sha(design_path),registration_roi=parent['registration_roi'],
    provenance=dict(main_donor_sha256=sha(donor),bottle_donor_sha256=sha(second_donor),background=cfg['configuration']['background_sha256']),
    asset_correction=dict(preflight_rgb='captures/two_center_day/000.png',preflight_sha256=sha(out/'render-preflight-bundled.py'),
        adopted_before_scoring=True,bottle_component_ids=[i for i,_ in retained],bottle_vertex_count=len(keep),
        explanation='Original merged glass-bottle asset contained a photography set and three examples. Only the center example and its attached surfaces remain. The low-polygon Pepsi can is a single can with raised lettering. The iMac screen and support are two components of the same monitor. Its yaw faces the camera.'),
    visibility_method='Cycles object-index pixels from the same render for exact visible box and area. Fraction of isolated in-image surface is estimated using a six-pixel ray grid against the evaluated mesh; transparent surfaces follow Blender pass conventions. Static background is unannotated. Fully occluded objects keep IDs and no visible box.',
    class_note=design['classification_note'],targets=[dict(id='CokeCan',registration=refs,queries=queries)])
(out/'manifest.json').write_text(json.dumps(manifest,indent=1))
print('MULTI ADOPTION FIXTURE COMPLETE',flush=True)
