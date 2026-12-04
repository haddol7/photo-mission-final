"""Paired RGB trials using the existing edge engine, registration and camera paths."""
import json
import os
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / "clutter"))
from paired import call, read, runtime, sha, write


def packaging(model_dir):
    fonts = "/usr/share/fonts/truetype/dejavu/DejaVuSans"
    large = ImageFont.truetype(fonts + "-Bold.ttf", 36)
    small = ImageFont.truetype(fonts + ".ttf", 16)
    colors = ["#b92c33", "#1c7589", "#356845", "#a74611", "#414677", "#8d305f"]
    names = ["CHERRY", "OCEAN", "LIME", "MANGO", "NIGHT", "BERRY"]
    for index, (color, name) in enumerate(zip(colors, names)):
        image = Image.new("RGB", (224, 240), color)
        draw = ImageDraw.Draw(image)
        draw.rectangle((7, 7, 216, 232), outline="ivory", width=3)
        draw.text((15, 15), "MARKET  /  0" + str(index + 1), font=small, fill="white")
        draw.ellipse((73, 43, 155, 125), outline="ivory", width=9)
        draw.line((32, 106, 183, 54), fill="ivory", width=6)
        draw.text((17, 127), name, font=large, fill="ivory")
        draw.text((17, 175), "SPARKLING   330 ml", font=small, fill="white")
        for k in range(28):
            x = 19 + 5*k
            draw.rectangle((x, 205, x + 1 + (k*7 % 3), 224), fill="ivory")
        image.save(model_dir / f"label{index}.png")


def run(model):
    d = here / model
    d.mkdir(exist_ok=True)
    packaging(d)
    old = read(here.parent / "clutter" / model / "config.json")
    src = Path(old["source"])
    source = read(src / "manifest.json")
    t = next(t for t in source["targets"] if t["id"] == model)
    q = {q["id"]: q["frames"] for q in t["queries"]}
    day, night = ("day_front", "night_front") if model == "CokeCan" else ("near_day", "night_lit")
    tasks = []
    for lighting, path in [("day", day), ("night_lit", night)]:
        for label in ["same_instance", "different_instance", "target_absent"]:
            tasks.append(dict(key=lighting + "_" + label, label=label, lighting=lighting, frames=q[path]))
    if model == "CokeCan":
        for path, lighting in [("day_side", "day"), ("night_side", "night_lit")]:
            tasks.append(dict(key=path, label="same_instance", lighting=lighting, frames=q[path]))
    cfg = {k: old[k] for k in ["model", "target", "spot", "lighting", "donor", "background", "configuration"]}
    cfg.update(tasks=tasks, registration=t["registration"] if model=="CokeCan" else [])
    write(d / "config.json", cfg)
    call([str(runtime / "blender-4.5.9-linux-x64/blender"), "--background", "--factory-startup",
          "--disable-autoexec", "--python-exit-code", "2", "--python", str(here/"render.py"), "--", str(d)], d/"render.log")
    rendered = read(d/"rendered.json")
    clean = []
    for frame in t["registration"]:
        dest = d / "reference" / Path(frame["path"]).name
        dest.parent.mkdir(exist_ok=True)
        if not dest.exists():
            os.link(src/frame["path"], dest)
        assert sha(dest) == frame["sha256"]
        clean.append(dict(frame,path=str(dest.relative_to(d))))
    queries, plans = [], []
    for task in tasks:
        for setup in ["plain", "shelf"]:
            key = task["key"] + "_" + setup
            frames = rendered[key]
            assert len(frames) == len(task["frames"])
            for frame, original in zip(frames,task["frames"]):
                assert frame["timestamp"]==original["timestamp"] and max(abs(a-b) for row,ref in zip(
                    frame["camera_matrix_world"],original["camera_matrix_world"]) for a,b in zip(row,ref))<1e-5
            desc = ("기존 야외 배경" if setup=="plain" else "상품 진열대 배경")
            queries.append(dict(id=key,condition=desc,label=task["label"],frames=frames))
            plans.append(dict(id=key,frames=[dict(lighting=task["lighting"]) for _ in frames]))
    write(d/"plan.json", dict(targets=[dict(id=model,queries=plans)]))
    banks = {"plain":clean}
    if model=="CokeCan":
        banks["shelf"]=rendered["registration_shelf"]
    for bank, registration in banks.items():
        scene=dict(source["scene"], gallery_plan_sha256=sha(d/"plan.json"), background_config=sha(d/"config.json"),
                   background_script=sha(here/"render.py"), source_manifest=sha(src/"manifest.json"),bank=bank)
        manifest=dict(schema_version=1,scene=scene,render_complete=True,registration_roi=source["registration_roi"],
                      targets=[dict(id=model,registration=registration,queries=queries)])
        path=d/(bank+".json")
        write(path,manifest)
        out=d/(bank+"-results.json")
        call([sys.executable,"final_project/tests/benchmark_rendered_scene.py",str(path),"--output",str(out)],d/(bank+"-bench.log"))
        print(model,bank,out,flush=True)


if __name__=="__main__":
    run(sys.argv[1])
