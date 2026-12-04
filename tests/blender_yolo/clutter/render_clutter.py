"""Only RGB goes to the recognizer. World transforms and visibility tags stay in the fixture manifest."""
import hashlib,json,math,sys
from pathlib import Path
from types import SimpleNamespace
import bpy
from mathutils import Vector,Matrix

d=Path(sys.argv[-1]);w=d.parent;root=w.parents[2]
sys.path.insert(0,str(root/'final_project/tests'))
import render_outdoor_scene as r
c=json.loads((d/'config.json').read_text())
stamp=hashlib.sha256((d/'config.json').read_bytes()+Path(__file__).read_bytes()).hexdigest()
bpy.ops.wm.open_mainfile(filepath=c['background'],load_ui=False,use_scripts=False)
settings=c['configuration']
scene=bpy.data.scenes[settings['scene_name']]
bpy.context.window.scene=scene
r.configure_cycles(scene,SimpleNamespace(**settings))
spot=Vector(c['spot']); spec=c['target']; model=c['model']
names=spec['object_names']+spec['replacement_object_names']
imported,_=r.import_donor_objects(scene,Path(c['donor']),names)
extras,_=r.import_donor_objects(scene,w.parent/'everyday-objects/public-models.blend',['Public_CokeBottle','Public_CokeCan','Public_Pepsi','Public_iMacPro'])
for o in [*imported.values(),*extras.values()]:o.hide_render=True
whole=[imported[n] for n in spec['object_names']]
wrong=[imported[n] for n in spec['replacement_object_names']]
originals={ob.name:ob.matrix_world.copy() for ob in imported.values()}
def placement(group,position,yaw):
    for ob in group:ob.matrix_world=originals[ob.name].copy()
    bpy.context.view_layer.update()
    r.set_fixture(group,originals,position,yaw)
placement(whole,spot,spec.get('fixture_yaw_deg',0))
size=r.bounds_for_objects(whole)['dimensions']
extent=max(size)
props=['Public_CokeBottle','Public_iMacPro'] if model!='iMacPro' else ['Public_CokeCan','Public_Pepsi']
def clone(o):
    duplicate=o.copy();scene.collection.objects.link(duplicate);duplicate.hide_render=True;return duplicate
bank=[[clone(extras[k])] for k in props]+[[clone(o) for o in whole]]
for group in bank:
    originals.update({o.name:o.matrix_world.copy() for o in group})
axis=Vector((0,1,0)) if model=='barrel' else Vector((1,0,0))
back=Vector((1,0,0)) if model=='barrel' else Vector((0,-1,0))
for group,sign in zip(bank,(1,-1,1)):
    placement(group,spot+(sign*.65*extent)*axis+.17*extent*back,spec.get('fixture_yaw_deg',0) if group is bank[2] else 160)
placement(wrong,spot,0)
cam=bpy.data.objects.new('ClutterTestCamera',bpy.data.cameras.new('ClutterTestCamera'))
scene.collection.objects.link(cam);scene.camera=cam
cam.data.sensor_width=36;cam.data.sensor_fit='HORIZONTAL';cam.data.clip_start=.02;cam.data.clip_end=500
state=r.illumination_state(scene);light=r.create_fixture_light(scene,spot)
records={}
for task in c['tasks']:
    label=task['label']; layout=task['layout'];key=task['key']+'_'+layout
    selected=whole if label=='same_instance' else wrong
    neighbor1=bank[2] if layout=='target_at_side' else bank[0]
    for ob in [*imported.values(),*(o for group in bank for o in group)]:ob.hide_render=True
    for ob in [*selected,*neighbor1,*bank[1]]:ob.hide_render=False
    seq=[]
    for i,item in enumerate(task['frames']):
        f=item['original'];r.apply_illumination(scene,state,c['lighting'][item['light']],light)
        cam.matrix_world=Matrix(f['camera_matrix_world']);cam.data.lens=f['camera_pose']['lens_mm']
        bpy.context.view_layer.update()
        dest=d/'crowded'/key/f'{i:03}.png';dest.parent.mkdir(parents=True,exist_ok=True)
        actual=r.render_png(scene,dest,stamp)
        assert max(abs(a-b) for row1,row2 in zip(actual['camera_matrix_world'],f['camera_matrix_world']) for a,b in zip(row1,row2))<.00001
        actual.update(path=str(dest.relative_to(d)),camera_pose=f['camera_pose'],timestamp=f['timestamp'],
                      central_bbox=r.projected_bounds(scene,cam,selected),
                      neighbor_bounds=[r.projected_bounds(scene,cam,g) for g in [neighbor1,bank[1]]])
        seq.append(actual)
    records[key]=seq
(d/'scene-records.json').write_text(json.dumps(records,indent=1))
