"""Blender test fixtures for scene-presence semantics, no labels in inference."""
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import bpy
from mathutils import Vector, Matrix

pilot = Path(__file__).resolve().parent
audit = pilot.parent
sys.path.insert(0, str(audit.parents[1] / 'final_project/tests'))
import render_outdoor_scene as render

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def fixture(model):
    base = audit / 'clutter' / model
    out = pilot / 'side' / model
    out.mkdir(parents=True, exist_ok=True)
    config = read(base/'config.json')
    parent = read(base/'solo.json')
    source = parent['targets'][0]
    bpy.ops.wm.open_mainfile(filepath=config['background'], load_ui=False, use_scripts=False)
    scene = bpy.data.scenes[config['configuration']['scene_name']]
    bpy.context.window.scene = scene
    render.configure_cycles(scene, SimpleNamespace(**config['configuration']))
    spec = config['target']
    name = spec['object_names'][0]
    other = 'Public_Pepsi'
    more = 'Public_CokeBottle'
    objects,_ = render.import_donor_objects(scene, Path(config['donor']), [name,other,more])
    target, distractor, extra = (objects[n] for n in (name, other, more))
    clone = target.copy()
    scene.collection.objects.link(clone)
    group = [target, distractor, extra, clone]
    originals = {ob.name:ob.matrix_world.copy() for ob in group}
    spot = Vector(config['spot'])
    scale = max(render.bounds_for_objects([target])['dimensions'])
    def place(ob, lateral, depth=0):
        ob.matrix_world = originals[ob.name].copy()
        bpy.context.view_layer.update()
        render.set_fixture([ob], originals, spot+Vector((lateral*scale,depth*scale,0)), spec['fixture_yaw_deg'])
    cam = bpy.data.objects.new('PresenceTest',bpy.data.cameras.new('Presence'))
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam.data.sensor_width=36
    cam.data.sensor_fit='HORIZONTAL'
    cam.data.clip_start=.02
    cam.data.clip_end=500
    lamp=render.create_fixture_light(scene,spot)
    prior=render.illumination_state(scene)
    stamp=hashlib.sha256(Path(__file__).read_bytes()+(base/'config.json').read_bytes()).hexdigest()
    trials=[]
    for task, sign, light, mode in [
        ('side_day',1,'day','present'),('side_night',-1,'night_lit','present'),
        ('absent_day',1,'day','absent'),('clone_only_day',1,'day','clone')]:
        for ob in group: ob.hide_render=True
        visible = [distractor,extra]
        place(distractor,0)
        place(extra,-sign*.48,.08)
        if mode!='absent':
            specimen=target if mode=='present' else clone
            place(specimen,sign*.48,.03)
            visible.append(specimen)
        for ob in visible:ob.hide_render=False
        take=next(t for t in config['tasks'] if t['key']==('night_front' if light=='night_lit' else 'day_front'))
        frames=[]
        for i, step in enumerate(take['frames']):
            ref=step['original']
            render.apply_illumination(scene,prior,config['lighting'][light],lamp)
            cam.matrix_world=Matrix(ref['camera_matrix_world'])
            cam.data.lens=ref['camera_pose']['lens_mm']
            bpy.context.view_layer.update()
            path=out/task/f'{i:03}.png'
            path.parent.mkdir(exist_ok=True)
            f=render.render_png(scene,path,stamp)
            f.update(path=str(path.relative_to(out)),timestamp=ref['timestamp'],camera_pose=ref['camera_pose'],
                instance_bounds={ob.name:render.projected_bounds(scene,cam,[ob]) for ob in visible},
                target_bbox=render.projected_bounds(scene,cam,[target]) if mode=='present' else None)
            frames.append(f)
        trials.append(dict(id=task,label='same_instance' if mode=='present' else 'target_absent',
            lighting=light,condition=task, target_logical_id=name,clone_logical_id=clone.name,frames=frames))
    refs=[{**f,'path':str((base/f['path']).relative_to(audit))} for f in source['registration']]
    for f in refs:f['path']='../../../'+f['path']
    manifest=dict(render_complete=True,source='clutter/'+model+'/solo.json',configuration_sha256=stamp,registration_roi=parent['registration_roi'],
            targets=[dict(id=model,registration=refs,queries=trials)])
    (out/'manifest.json').write_text(json.dumps(manifest,indent=1))
    print(model,'complete',flush=True)

for item in sys.argv[sys.argv.index('--')+1:]:fixture(item)
