"""Render a stationary shop shelf in world coordinates; no labels or masks go to inference."""
import hashlib
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace
import bpy
from mathutils import Matrix, Vector

d = Path(sys.argv[-1])
root = d.parents[3]
sys.path.insert(0, str(root / "final_project/tests"))
import render_outdoor_scene as r

c = json.loads((d/"config.json").read_text())
stamp = hashlib.sha256(Path(__file__).read_bytes() + (d/"config.json").read_bytes() +
                       b"".join((d/f"label{i}.png").read_bytes() for i in range(6))).hexdigest()
bpy.ops.wm.open_mainfile(filepath=c["background"],load_ui=False,use_scripts=False)
scene = bpy.data.scenes[c["configuration"]["scene_name"]]
bpy.context.window.scene=scene
r.configure_cycles(scene,SimpleNamespace(**c["configuration"]))
spec=c["target"]
imports,_=r.import_donor_objects(scene,Path(c["donor"]),spec["object_names"]+spec["replacement_object_names"])
right_obj=[imports[k] for k in spec["object_names"]]
wrong_obj=[imports[k] for k in spec["replacement_object_names"]]
spot=Vector(c["spot"])
originals={o.name:o.matrix_world.copy() for o in imports.values()}
r.set_fixture(right_obj, originals,spot,spec.get("fixture_yaw_deg",0),spec.get("fixture_anchor_offset_m",0))
r.set_fixture(wrong_obj,originals,spot)
size=max(r.bounds_for_objects(right_obj)["dimensions"])
back=Vector((1,0,0)) if c["model"]=="barrel" else Vector((0,-1,0))
right=Vector((back.y,-back.x,0))
up=Vector((0,0,1))
shelf_objects=[]

def point(x,y,z):
    return spot + size*(x*right+y*back+z*up)

def solid(name,rgb):
    m=bpy.data.materials.new(name)
    m.diffuse_color=(*rgb,1)
    return m

def box(name,x,y,z,width,depth,height,mat):
    bpy.ops.mesh.primitive_cube_add(size=1,location=point(x,y,z))
    ob=bpy.context.object
    ob.name=name
    ob.rotation_euler.z=math.atan2(right.y,right.x)
    ob.scale=(width*size,depth*size,height*size)
    ob.data.materials.append(mat)
    shelf_objects.append(ob)

def package_face(x,y,z,width,height,mat):
    corners=[point(x+dx,y,z+dz) for dx,dz in [(-width/2,0),(width/2,0),(width/2,height),(-width/2,height)]]
    mesh=bpy.data.meshes.new("Printed carton")
    mesh.from_pydata(corners,[],[(0,1,2,3)])
    uv=mesh.uv_layers.new()
    for i,xy in enumerate([(0,0),(1,0),(1,1),(0,1)]):
        uv.data[i].uv=xy
    ob=bpy.data.objects.new("Package label",mesh)
    scene.collection.objects.link(ob)
    mesh.materials.append(mat)
    shelf_objects.append(ob)

metal=solid("Shelf rails",(.14,.18,.19))
wood=solid("Shelf deck",(.32,.23,.16))
paper=solid("Carton side",(.66,.48,.30))
labels=[]
for n in range(6):
    m=bpy.data.materials.new("SKU "+str(n))
    m.use_nodes=True
    tex=m.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image=bpy.data.images.load(str(d/f"label{n}.png"))
    m.node_tree.links.new(tex.outputs["Color"],m.node_tree.nodes.get("Principled BSDF").inputs["Base Color"])
    labels.append(m)

for post in [-2.85,0,2.85]:
    box("Upright",post,1.63,1.04,.055,.11,2.08,metal)
for row in range(4):
    z=.015+row*.50
    box("Shelf board",0,1.25,z,5.8,.82,.045,wood)
    box("Front rail",0,.848,z+.007,5.8,.048,.064,metal)
    for col in range(15):
        x=(col-7)*.38
        width=.29+.015*((col+row)%4)
        height=.32+.035*((2*col+row)%4)
        front=.90+.055*((col+2*row)%4)
        bottom=z+.024
        box("Product carton",x,front+.11,bottom+height/2,width,.22,height,paper)
        package_face(x,front-.002,bottom,width,height,labels[(col*5+row*2+col//4)%6])

cam=bpy.data.objects.new("Matched input camera",bpy.data.cameras.new("Matched camera"))
scene.collection.objects.link(cam)
scene.camera=cam
cam.data.sensor_width=36
cam.data.sensor_fit="HORIZONTAL"
cam.data.clip_start=.02
cam.data.clip_end=500
state=r.illumination_state(scene)
practical=r.create_fixture_light(scene,spot)
records={}
tasks=list(c["tasks"])
if c["registration"]:
    tasks.append(dict(key="registration",label="same_instance",lighting="day",frames=c["registration"]))
for task in tasks:
    for setup in (["shelf"] if task["key"]=="registration" else ["plain","shelf"]):
        for ob in shelf_objects:
            ob.hide_render=setup=="plain"
        for group,label in [(right_obj,"same_instance"),(wrong_obj,"different_instance")]:
            for ob in group:
                ob.hide_render=task["label"]!=label
        key=task["key"]+"_"+setup
        frames=[]
        for i,ref in enumerate(task["frames"]):
            r.apply_illumination(scene,state,c["lighting"][task["lighting"]],practical)
            cam.matrix_world=Matrix(ref["camera_matrix_world"])
            cam.data.lens=ref["camera_pose"]["lens_mm"]
            bpy.context.view_layer.update()
            dest=d/"rgb"/key/f"{i:03}.png"
            dest.parent.mkdir(parents=True,exist_ok=True)
            f=r.render_png(scene,dest,stamp)
            f.update(path=str(dest.relative_to(d)),camera_pose=ref["camera_pose"],timestamp=ref["timestamp"])
            group=right_obj if task["label"]=="same_instance" else wrong_obj
            f["evaluation_bbox"]=r.projected_bounds(scene,cam,group)
            frames.append(f)
        records[key]=frames
(d/"rendered.json").write_text(json.dumps(records))
