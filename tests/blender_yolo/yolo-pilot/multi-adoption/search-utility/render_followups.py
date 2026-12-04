"""Generate two matched operator responses for every explicit first recenter cue."""
import hashlib,json,os,sys
from pathlib import Path
import bpy
import numpy as np
from mathutils import Matrix,Vector

output=Path(__file__).resolve().parent
parent=output.parent
sys.path.insert(0,str(output))
import frozen_scene as s
r=s.r
def read(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

assert sha(parent/'render.py')=='1d7a1f750c5c403dc3ae58739c9fa7469b88a4b4ba88f88c4c5cf7ad7f62e45d'
original=read(parent/'manifest.json')
history=read(parent/'replay.json')
assert history['manifest_sha256']==sha(parent/'manifest.json')
assert history['detections_sha256']==sha(parent/'detections.json')
stamp=hashlib.sha256((sha(Path(__file__))+sha(Path(s.__file__))+history['manifest_sha256']+sha(parent/'replay.json')).encode()).hexdigest()
plan={k:(kind,light,yaw,layout) for k,kind,light,yaw,layout in s.design['queries']}
walk=[(0,.10,0),(.065,.12,.025),(-.045,.14,.01),(.115,.16,.04),(.01,.18,0)]


def select(data):
    for i,frame in enumerate(data['trace']):
        found=[t for t in frame['tracks'] if t['track']==frame['chosen_track'] and t['visual_ready'] and not t['aimed']
               and t['direction']=='closer' and frame['direction']=='closer' and '가운데' in frame['reason']]
        if len(found)==1:
            t=found[0]
            return dict(index=i,timestamp=frame['timestamp'],sha256=frame['sha256'],box=t['box'],track=t['track'],
                        cls=t['cls'],reason=frame['reason'],source_path=frame['path'])
    return None


def move(matrix,lens,uv):
    # Camera basis rotated toward the chosen ray, ensuring equal Euclidean
    # forward/side/rise displacement and identical step lengths for both arms.
    origin=matrix.translation
    ratio=s.scene.render.resolution_y/s.scene.render.resolution_x
    local=Vector(((uv[0]-.5)*36/lens,(.5-uv[1])*36*ratio/lens,-1)).normalized()
    direction=(matrix.to_3x3() @ local).normalized()
    side=direction.cross(matrix.to_3x3() @ Vector((0,1,0))).normalized()
    up=side.cross(direction).normalized()
    focus=origin+1.3*direction
    return [(origin+right*side+ahead*direction+rise*up,focus) for right,ahead,rise in walk]


def restore_scene(layout):
    for n,ob in s.objects.items():
        ob.hide_render=n not in layout
        if n not in layout:continue
        x,y=layout[n]
        ob.matrix_world=s.originals[ob.name].copy()
        bpy.context.view_layer.update()
        r.set_fixture([ob],s.originals,s.spot+s.target_height*(s.right*x+s.toward*y),
                      90 if n=='screen' else s.spec['fixture_yaw_deg'])


def render(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    mask=path.with_name(path.stem+'-index.npz')
    rec=r.render_png(s.scene,path,stamp)
    ids=s.pass_pixels(mask)
    return rec,ids,mask


selection={k:select(v['yolo']) for k,v in history['queries'].items()}
assert set(selection)=={q['id'] for q in original['targets'][0]['queries']}
(output/'selection.json').write_text(json.dumps(selection,ensure_ascii=False,indent=1))
queries=[]
qa=[]
for q in original['targets'][0]['queries']:
    key=q['id']
    trigger=selection[key]
    if trigger is None:continue
    frame=q['frames'][trigger['index']]
    assert sha(parent/frame['path'])==frame['sha256']==trigger['sha256']
    assert sha(parent/frame['index_mask_path'])==frame['index_sha256']
    kind,light,yaw,layout=plan[key]
    restore_scene(layout)
    r.apply_illumination(s.scene,s.state,s.cfg['lighting'][light],s.lamp)
    # Position and lens from the real substrate capture at trigger time.
    camera_matrix=Matrix(frame['camera_matrix_world'])
    orig_take=next(t for t in s.cfg['tasks'] if t['key']==('day_front' if light=='day' else 'night_front'))
    lens=orig_take['frames'][trigger['index']]['original']['camera_pose']['lens_mm']
    s.cam.matrix_world=camera_matrix
    s.cam.data.lens=lens
    bpy.context.view_layer.update()
    _,ids,_=render(output/'restore'/key/'trigger.png')
    src=np.load(parent/frame['index_mask_path'],allow_pickle=False)['index']
    agreement=float((ids==src).mean())
    assert agreement>=.999,(key,agreement)
    qa.append(dict(source_query=key,source_pixel_id_agreement=agreement,source_index_sha256=frame['index_sha256'],
                   restored_frame_path=f'restore/{key}/trigger.png'))
    box=trigger['box']
    for action,uv in [('candidate',((box[0]+box[2])/2,(box[1]+box[3])/2)),('center',(.5,.5))]:
        follow=key+'__'+action
        ff=[]
        for i,(loc,focus) in enumerate(move(camera_matrix,lens,uv)):
            r.point_camera(s.cam,loc,focus)
            bpy.context.view_layer.update()
            p=output/'captures'/follow/f'{i:03}.png'
            rec,ids,mask=render(p)
            objs=[]
            for n in layout:
                ob=s.objects[n];mesh,coco,_=s.design['instances'][n]
                cls=None if n=='screen' else coco
                objs.append(dict(id=n,mesh=mesh,coco=cls,coco_class=cls,coco_proxy='tv' if n=='screen' else None,
                                 pass_index=ob.pass_index,**s.visible(s.scene,s.cam,ob,ids)))
            rec.update(path=str(p.relative_to(output)),timestamp=round(trigger['timestamp']+.4*(i+1),4),instances=objs,
                       camera_pose=dict(location=list(loc),focus=list(focus),lens_mm=lens),
                       index_mask_path=str(mask.relative_to(output)),index_sha256=sha(mask))
            ff.append(rec)
        queries.append(dict(id=follow,source_query=key,action=action,trigger=trigger,source_layout_verified=True,
                            condition='matched_followup',scene_kind=kind,lighting=light,label=q['label'],target_id=q['target_id'],
                            target_instance_id=q['target_id'],aim_uv=uv,frames=ff))
        print('FOLLOWUP',follow,len(ff),'restoration',agreement,flush=True)

refs=[dict(f,path=os.path.relpath(parent/f['path'],output)) for f in original['targets'][0]['registration']]
manifest=dict(render_complete=True,configuration_sha256=stamp,source_manifest_sha256=sha(parent/'manifest.json'),
              source_replay_sha256=sha(parent/'replay.json'),source_detections_sha256=sha(parent/'detections.json'),
              original_renderer_sha256=sha(parent/'render.py'),refrozen_scene_sha256=sha(Path(s.__file__)),
              operator_code_sha256=sha(Path(__file__)),registration_roi=original['registration_roi'],
              selection={k:dict(status='triggered',trigger=v) if v else dict(status='not_run',reason='no_explicit_recenter_in_trace') for k,v in selection.items()},
              restoration=qa,visibility_method=original['visibility_method'],operator=dict(virtual_focus_range_m=1.3,
              walk_right_forward_up_m=walk,wait_between_samples_s=.4,condition='equal physical forward/side/rise magnitudes in each ray-aligned orthonormal basis'),
              targets=[dict(id='CokeCan',registration=refs,queries=queries)])
(output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=1))
print('FOLLOWUP_COMPLETE',len(queries),flush=True)
