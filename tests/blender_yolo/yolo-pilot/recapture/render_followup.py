"""Simulate responding to the first actual recenter guide; renderer truth is for scoring only."""
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import bpy
from mathutils import Matrix, Vector

here = Path(__file__).resolve().parent
pilot = here.parent
audit = pilot.parent
sys.path.insert(0, str(audit.parents[1]/'final_project/tests'))
import render_outdoor_scene as render


def read(p):
    return json.loads(p.read_text())


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def first_recenter(data):
    for i, step in enumerate(data['trace']):
        nominated = [t for t in step['tracks'] if t['track'] == step['chosen_track']
                     and t['visual_ready'] and not t['aimed'] and t['direction'] == 'closer']
        if len(nominated) == 1:
            t = nominated[0]
            return dict(index=i, sha256=step['sha256'], timestamp=step['timestamp'],
                        box=t['box'], track=t['track'], cls=t['cls'], reason=t['reason'],
                        direction=t['direction'], source_path=step['path'])
    return None


def operator_path(pose, width, height, box):
    # Pick a viewing ray solely from the displayed detection and the source lens.
    # Use a fixed arm-length-plus-step range in the scene's metre units; the operator
    # has no object depth, mesh bounds, target label, or segment ground truth.
    pose_matrix = Matrix(pose['matrix_world'])
    origin = pose_matrix.translation
    u = (box[0] + box[2]) / 2
    v = (box[1] + box[3]) / 2
    ray_cam = Vector(((u-.5)*36/pose['lens_mm'], (.5-v)*36*(height/width)/pose['lens_mm'], -1)).normalized()
    ray = (pose_matrix.to_3x3() @ ray_cam).normalized()
    focus = origin + 1.3 * ray
    right = pose_matrix.to_3x3() @ Vector((1, 0, 0))
    up = pose_matrix.to_3x3() @ Vector((0, 1, 0))
    # Approach 10–18 cm while viewing several angles. The same motion is used in
    # every triggered trial, before consulting any follow-up recognition result.
    walk = [(0,.10,0), (.065,.12,.025), (-.045,.14,.01), (.115,.16,.04), (.01,.18,0)]
    return [(origin + forward*ray + side*right + rise*up, focus) for side, forward, rise in walk]


def main():
    base = audit/'clutter/CokeCan'
    config = read(base/'config.json')
    side = pilot/'side/CokeCan'
    orig = read(side/'manifest.json')
    old_path = pilot/'improved-v1/replay-side-CokeCan.json'
    old = read(old_path)
    assert old['manifest_sha256'] == digest(side/'manifest.json')
    assert old['algorithm_sha256'] == digest(pilot/'improved_candidates.py')
    bpy.ops.wm.open_mainfile(filepath=config['background'], load_ui=False, use_scripts=False)
    scene = bpy.data.scenes[config['configuration']['scene_name']]
    bpy.context.window.scene = scene
    render.configure_cycles(scene, SimpleNamespace(**config['configuration']))
    spec = config['target']
    names = [spec['object_names'][0], 'Public_Pepsi', 'Public_CokeBottle']
    objects,_ = render.import_donor_objects(scene, Path(config['donor']), names)
    target, distractor, extra = (objects[n] for n in names)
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

    cam = bpy.data.objects.new('PresenceTest', bpy.data.cameras.new('Presence'))
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam.data.sensor_width=36
    cam.data.sensor_fit='HORIZONTAL'
    cam.data.clip_start=.02
    cam.data.clip_end=500
    lamp=render.create_fixture_light(scene,spot)
    prior=render.illumination_state(scene)
    stamp = digest(Path(__file__))
    queries = []
    for q in orig['targets'][0]['queries']:
        key=q['id']
        trigger=first_recenter(old['queries'][key]['yolo'])
        row=dict(id=key+'_recapture',source_query=key,label=q['label'],lighting=q['lighting'],
                 condition='recenter_and_approach',trigger=trigger,frames=[])
        queries.append(row)
        if trigger is None:
            row['not_run']='선행 촬영에서 단일 인식 후보를 가운데에 두라는 안내가 발생하지 않았습니다.'
            continue
        original=q['frames'][trigger['index']]
        assert original['sha256']==trigger['sha256']
        # This part restores the corresponding *source* layout, including the
        # physically distinct twin in the negative trial. It cannot choose aim.
        for ob in group: ob.hide_render=True
        sign=-1 if q['lighting']=='night_lit' else 1
        visible = [distractor,extra]
        place(distractor,0)
        place(extra,-sign*.48,.08)
        if key!='absent_day':
            specimen=clone if key=='clone_only_day' else target
            place(specimen,sign*.48,.03)
            visible.append(specimen)
        for ob in visible: ob.hide_render=False
        render.apply_illumination(scene,prior,config['lighting'][q['lighting']],lamp)
        pose=original['camera_pose']
        cam.data.lens=pose['lens_mm']
        cam.matrix_world=Matrix(pose['matrix_world'])
        bpy.context.view_layer.update()
        restored={ob.name:render.projected_bounds(scene,cam,[ob]) for ob in visible}
        if restored != original['instance_bounds']:
            raise ValueError('Restored scene geometry differs from the trigger view')
        row['source_layout_verified']=True
        row['camera_model']='ray through detected box center, virtual aim distance 1.3 m, 10–18 cm physical approach'
        destination=here/key
        destination.mkdir(exist_ok=True)
        for i,(location,focus) in enumerate(operator_path(pose,scene.render.resolution_x,scene.render.resolution_y,trigger['box'])):
            render.point_camera(cam,location,focus)
            bpy.context.view_layer.update()
            path=destination/f'{i:03}.png'
            f=render.render_png(scene,path,stamp)
            f.update(path=str(path.relative_to(here)),timestamp=round(i*.4,2),
                     camera_pose=dict(location=list(location),focus=list(focus),lens_mm=cam.data.lens,
                                      matrix_world=render.matrix(cam.matrix_world)),
                     instance_bounds={ob.name:render.projected_bounds(scene,cam,[ob]) for ob in visible},
                     target_bbox=render.projected_bounds(scene,cam,[target]) if target in visible else None)
            row['frames'].append(f)
    reg=[dict(f,path=os.path.relpath(side/f['path'],here)) for f in orig['targets'][0]['registration']]
    manifest=dict(render_complete=True, source=str((side/'manifest.json').relative_to(audit)),
                  source_sha256=digest(side/'manifest.json'), first_run_sha256=digest(old_path),
                  original_renderer_sha256=digest(pilot/'render_side.py'), operator_renderer_sha256=stamp,
                  registration_roi=orig['registration_roi'], targets=[dict(id='CokeCan',registration=reg,queries=queries)])
    (here/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=1))


if __name__=='__main__': main()
