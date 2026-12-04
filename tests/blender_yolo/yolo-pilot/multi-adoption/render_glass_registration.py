"""Capture the isolated glass bottle with the frozen reference camera's 18 actual views."""
import hashlib,json,sys
from pathlib import Path
from types import SimpleNamespace
import bpy
from mathutils import Matrix,Vector

home=Path(__file__).resolve().parent
audit=home.parents[1]
sys.path[:0]=[str(home),str(audit.parents[1]/'final_project/tests')]
import clean_bottle
import render_outdoor_scene as engine
read=lambda p:json.loads(p.read_bytes())
source=audit/'clutter/CokeCan'
out=home/'clean-host'
out.mkdir(exist_ok=True)
cfg=read(source/'config.json')
parent=read(source/'solo.json')
original=parent['targets'][0]['registration']
bpy.ops.wm.open_mainfile(filepath=cfg['background'],load_ui=False,use_scripts=False)
scene=bpy.data.scenes[cfg['configuration']['scene_name']]
bpy.context.window.scene=scene
engine.configure_cycles(scene,SimpleNamespace(**cfg['configuration']))
lib,_=engine.import_donor_objects(scene,Path(cfg['donor']),['Public_CokeCan','Public_CokeBottle'])
can=lib['Public_CokeCan'];can.hide_render=True
height=engine.bounds_for_objects([can])['dimensions'][2]
glass=lib['Public_CokeBottle']
kept=clean_bottle.isolate(glass)
ratio=1.35
glass.matrix_world=Matrix.Scale(ratio*height/engine.bounds_for_objects([glass])['dimensions'][2],4) @ glass.matrix_world
bpy.context.view_layer.update()
spot=Vector(cfg['spot'])
engine.set_fixture([glass],{glass.name:glass.matrix_world.copy()},spot,cfg['target']['fixture_yaw_deg'])
camera=bpy.data.objects.new('CleanBottleRegistration',bpy.data.cameras.new('Reg'))
scene.collection.objects.link(camera);scene.camera=camera
camera.data.sensor_width=36;camera.data.sensor_fit='HORIZONTAL';camera.data.clip_start=.02;camera.data.clip_end=500
lamp=engine.create_fixture_light(scene,spot)
state=engine.illumination_state(scene)
stamp=hashlib.sha256(Path(__file__).read_bytes()+Path(clean_bottle.__file__).read_bytes()+(source/'config.json').read_bytes()).hexdigest()
frames=[]
for i,old in enumerate(original):
    mat=Matrix(old['camera_matrix_world'])
    # Same relative angle, lens and subject scale as the existing enrollment;
    # homogeneous scaling around the common foot position accounts for taller bottle.
    mat.translation=spot+ratio*(mat.translation-spot)
    camera.matrix_world=mat
    camera.data.lens=old['camera_pose']['lens_mm']
    engine.apply_illumination(scene,state,cfg['lighting']['day'],lamp)
    bpy.context.view_layer.update()
    dest=out/f'{i:03}.png'
    item=engine.render_png(scene,dest,stamp)
    item.update(path=dest.name,timestamp=old['timestamp'])
    frames.append(item)
manifest=dict(render_complete=True,configuration_hash=stamp,registration_roi=parent['registration_roi'],
    targets=[dict(id='CleanCokeBottle',registration=frames,queries=[])],retained_asset_vertices=kept,
    provenance='Same central eight-component single-bottle mesh as multi-adoption/verified-rgb; same 18 reference camera angles, lens and timestamps, same query fixture dimensions. Camera spacing is scaled 1.35 with physical subject height.')
(out/'manifest.json').write_text(json.dumps(manifest,indent=1))
print('CLEAN GLASS HOST CAPTURE COMPLETE',len(frames),kept,flush=True)
