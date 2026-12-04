"""Held-out rotated camera, identical scene for all three independent object instances."""
import hashlib,json,math,os,sys
from pathlib import Path
from types import SimpleNamespace
import bpy
from mathutils import Matrix,Vector

out=Path(__file__).resolve().parent
audit=out.parents[2]
sys.path.insert(0,str(audit.parents[1]/'final_project/tests'))
import render_outdoor_scene as r
def read(p):return json.loads(p.read_text())
base=audit/'clutter/CokeCan'
cfg=read(base/'config.json')
original=read(base/'solo.json')
spec=cfg['target'];spot=Vector(cfg['spot'])
bpy.ops.wm.open_mainfile(filepath=cfg['background'],load_ui=False,use_scripts=False)
scene=bpy.data.scenes[cfg['configuration']['scene_name']]
bpy.context.window.scene=scene
r.configure_cycles(scene,SimpleNamespace(**cfg['configuration']))
name=spec['object_names'][0]
obs,_=r.import_donor_objects(scene,Path(cfg['donor']),[name])
source=obs[name]
r.set_fixture([source],{source.name:source.matrix_world.copy()},spot,spec['fixture_yaw_deg'])
clone=source.copy();scene.collection.objects.link(clone)
marked=source.copy();marked.data=source.data.copy();scene.collection.objects.link(marked)
for i,mat in enumerate(list(marked.data.materials)):
    mat=mat.copy()
    marked.data.materials[i]=mat
    nt=mat.node_tree
    nodes=nt.nodes
    surface=next(n for n in nodes if n.type=='OUTPUT_MATERIAL').inputs['Surface']
    existing=surface.links[0].from_socket
    coord=nodes.new('ShaderNodeTexCoord')
    xyz=nodes.new('ShaderNodeSeparateXYZ')
    nt.links.new(coord.outputs['Generated'],xyz.inputs[0])
    gt=nodes.new('ShaderNodeMath');gt.operation='GREATER_THAN';gt.inputs[1].default_value=.36
    lt=nodes.new('ShaderNodeMath');lt.operation='LESS_THAN';lt.inputs[1].default_value=.56
    for op in (gt,lt): nt.links.new(xyz.outputs['Z'],op.inputs[0])
    inside=nodes.new('ShaderNodeMath');inside.operation='MULTIPLY'
    nt.links.new(gt.outputs[0],inside.inputs[0]);nt.links.new(lt.outputs[0],inside.inputs[1])
    stripe=nodes.new('ShaderNodeBsdfDiffuse');stripe.inputs['Color'].default_value=(.015,.95,.72,1.)
    mix=nodes.new('ShaderNodeMixShader')
    nt.links.new(inside.outputs[0],mix.inputs[0]);nt.links.new(existing,mix.inputs[1]);nt.links.new(stripe.outputs[0],mix.inputs[2])
    nt.links.new(mix.outputs[0],surface)
cam=bpy.data.objects.new('IndependentCamera',bpy.data.cameras.new('IndependentCamera'))
scene.collection.objects.link(cam);scene.camera=cam
cam.data.sensor_width=36;cam.data.sensor_fit='HORIZONTAL';cam.data.clip_start=.02;cam.data.clip_end=500
lamp=r.create_fixture_light(scene,spot); prior=r.illumination_state(scene)
stamp=hashlib.sha256(Path(__file__).read_bytes()+(base/'config.json').read_bytes()).hexdigest()
rotate=Matrix.Translation(spot) @ Matrix.Rotation(math.radians(7.3),4,'Z') @ Matrix.Translation(-spot)
take=next(t for t in cfg['tasks'] if t['key']=='day_front')
queries=[]
for case,show in [('registered_a',source),('same_brand_marked_b',marked),('exact_clone_c',clone)]:
    for ob in (source,marked,clone):ob.hide_render=ob is not show
    frames=[]
    for i,step in enumerate(take['frames']):
        ref=step['original']
        r.apply_illumination(scene,prior,cfg['lighting']['day'],lamp)
        cam.matrix_world=rotate @ Matrix(ref['camera_matrix_world']);cam.data.lens=ref['camera_pose']['lens_mm']
        bpy.context.view_layer.update()
        dest=out/case/f'{i:03}.png';dest.parent.mkdir(exist_ok=True)
        f=r.render_png(scene,dest,stamp)
        pose=dict(ref['camera_pose']);pose['location']=list(cam.matrix_world.translation)
        pose['focus']=list(rotate @ Vector(pose['focus']))
        f.update(path=str(dest.relative_to(out)),camera_pose=pose,timestamp=ref['timestamp'],
                 visible_box=r.projected_bounds(scene,cam,[show]),target_bbox=r.projected_bounds(scene,cam,[show]) if show is source else None)
        frames.append(f)
    queries.append(dict(id=case,label='same_instance' if show is source else 'different_instance',condition=case,
                        truth_instance=show.name,lighting='day',frames=frames))
refs=[dict(f,path=os.path.relpath(base/f['path'],out)) for f in original['targets'][0]['registration']]
manifest=dict(render_complete=True,baseline_reference='clutter/CokeCan/solo.json',characteristics='A is the existing unmarked object; B equals its mesh and original label except for a mint stripe in normalized source Z=.36 to .56. C is an unchanged physical duplicate. World yaw offset +7.3 degrees is fixed across takes.',
   configuration_hash=stamp,registration_roi=original['registration_roi'],targets=[dict(id='CokeCan',registration=refs,queries=queries)])
(out/'manifest.json').write_text(json.dumps(manifest,indent=1))
print('marked manifest ready',flush=True)
