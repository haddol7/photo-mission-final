"""Inspect and render a public 3D environment with Blender, without asset scripts.

Run with Blender in WSL, not the project Python interpreter::

    blender --background --factory-startup --disable-autoexec --python \
      final_project/tests/render_outdoor_scene.py -- \
      --blend /path/to/public_scene.blend --output .local/final-3d-audit/inspect

Rendered images are synthetic test inputs. Scene identities, camera poses and
geometry are evaluation metadata and must not be supplied to the matcher.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


WORKSPACE = Path(__file__).resolve().parents[2]


def sha256(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def vector(value):
    return [round(float(component), 7) for component in value]


def matrix(value):
    return [vector(row) for row in value]


def world_bounds(obj):
    if obj.type == "MESH" and len(obj.data.vertices) > 0:
        points = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    elif obj.instance_type == "COLLECTION" and obj.instance_collection:
        offset = obj.instance_collection.instance_offset
        points = [
            obj.matrix_world @ (member.matrix_world @ Vector(corner) - offset)
            for member in obj.instance_collection.all_objects if member.type == "MESH"
            for corner in member.bound_box
        ]
    else:
        return None
    if not points:
        return None
    low = Vector(tuple(min(point[axis] for point in points) for axis in range(3)))
    high = Vector(tuple(max(point[axis] for point in points) for axis in range(3)))
    return {
        "min": vector(low), "max": vector(high),
        "center": vector((low + high) / 2), "dimensions": vector(high - low),
    }


def image_inventory():
    result = []
    for image in bpy.data.images:
        if image.source != "FILE":
            continue
        resolved = Path(bpy.path.abspath(image.filepath))
        packed = image.packed_file is not None or bool(getattr(image, "packed_files", ()))
        result.append({
            "name": image.name, "source_path": image.filepath,
            "resolved_path": str(resolved), "packed": packed,
            "exists": resolved.is_file(), "cache_loaded": image.has_data,
            "dimensions": list(image.size) if image.has_data else None,
        })
    return result


def inventory(scene):
    objects = []
    for obj in scene.objects:
        entry = {
            "name": obj.name, "type": obj.type, "hidden_render": obj.hide_render,
            "hidden_viewport": obj.hide_viewport, "location": vector(obj.matrix_world.translation),
            "parent": obj.parent.name if obj.parent else None,
            "collections": [collection.name for collection in obj.users_collection],
        }
        if obj.type == "MESH":
            entry.update({
                "vertices": len(obj.data.vertices), "polygons": len(obj.data.polygons),
                "bounds": world_bounds(obj),
                "materials": [slot.material.name if slot.material else None for slot in obj.material_slots],
            })
        if obj.instance_type == "COLLECTION" and obj.instance_collection:
            entry["instance_collection"] = obj.instance_collection.name
            entry["instance_members"] = [member.name for member in obj.instance_collection.all_objects]
            entry["bounds"] = world_bounds(obj)
        if obj.type == "CAMERA":
            entry.update({
                "matrix_world": matrix(obj.matrix_world), "lens_mm": obj.data.lens,
                "clip_start": obj.data.clip_start, "clip_end": obj.data.clip_end,
            })
        if obj.type == "LIGHT":
            entry.update({"light_type": obj.data.type, "energy": obj.data.energy})
        objects.append(entry)
    images = image_inventory()
    return {
        "scene_name": scene.name, "active_camera": scene.camera.name if scene.camera else None,
        "available_scenes": [item.name for item in bpy.data.scenes],
        "world": scene.world.name if scene.world else None,
        "original_render_engine": scene.render.engine,
        "objects": objects,
        "counts": {
            "objects": len(objects),
            "meshes": sum(obj.type == "MESH" for obj in scene.objects),
            "collection_instances": sum(obj.instance_type == "COLLECTION" for obj in scene.objects),
            "file_images": len(images),
            "missing_unpacked_images": sum(not item["packed"] and not item["exists"] for item in images),
        },
        "images": images,
    }


def configure_cycles(scene, args):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = args.samples
    scene.cycles.use_denoising = True
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.seed = args.seed
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.cycles.transmission_bounces = 2
    scene.cycles.transparent_max_bounces = 4
    scene.cycles.volume_bounces = 0
    scene.render.resolution_x = args.width
    scene.render.resolution_y = args.height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15
    scene.render.use_file_extension = True
    scene.render.film_transparent = False
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.use_persistent_data = True
    scene.render.use_simplify = True
    if hasattr(scene.render, "simplify_subdivision_render"):
        scene.render.simplify_subdivision_render = 0
    for name in ("texture_limit", "texture_limit_render"):
        if hasattr(scene.cycles, name):
            setattr(scene.cycles, name, str(args.texture_limit))
    preferences = bpy.context.preferences.addons["cycles"].preferences
    diagnostics = []
    requested = [args.device] if args.device != "AUTO" else ["OPTIX", "CUDA", "CPU"]
    for device_type in requested:
        if device_type == "CPU":
            scene.cycles.device = "CPU"
            return {"selected": "CPU", "attempts": diagnostics}
        try:
            preferences.compute_device_type = device_type
            preferences.get_devices()
            devices = [{"name": item.name, "type": item.type, "id": item.id} for item in preferences.devices]
            matching = [item for item in preferences.devices if item.type == device_type]
            diagnostics.append({"backend": device_type, "devices": devices})
            if matching:
                for item in preferences.devices:
                    item.use = item.type == device_type
                scene.cycles.device = "GPU"
                return {"selected": device_type, "attempts": diagnostics}
        except (TypeError, RuntimeError) as error:
            diagnostics.append({"backend": device_type, "error": str(error)})
    raise RuntimeError(f"Requested render device was unavailable: {diagnostics}")


def point_camera(camera, location, focus):
    camera.location = Vector(location)
    direction = Vector(focus) - camera.location
    if direction.length < 1e-6:
        raise ValueError("Camera location must differ from its focus")
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def make_wide_camera(scene):
    candidates = [obj for obj in scene.objects if obj.type == "MESH" and not obj.hide_render and world_bounds(obj)]
    if not candidates:
        raise ValueError("No rendered mesh bounds exist for an automatic preview camera")
    # Huge backdrop/floor meshes can dwarf an otherwise compact scene.
    sizes = sorted(max(obj.dimensions) for obj in candidates if max(obj.dimensions) > 0)
    median = sizes[len(sizes) // 2]
    limited = [obj for obj in candidates if max(obj.dimensions) <= max(30.0, median * 20)]
    corners = [obj.matrix_world @ Vector(corner) for obj in limited for corner in obj.bound_box]
    low = Vector(tuple(min(point[axis] for point in corners) for axis in range(3)))
    high = Vector(tuple(max(point[axis] for point in corners) for axis in range(3)))
    center = (low + high) / 2
    span = max(high - low)
    data = bpy.data.cameras.new("AuditWideCamera")
    camera = bpy.data.objects.new("AuditWideCamera", data)
    scene.collection.objects.link(camera)
    data.lens = 38
    data.clip_end = max(1000, span * 10)
    point_camera(camera, center + Vector((span * 0.72, -span * 0.9, span * 0.65)), center)
    scene.camera = camera
    return camera


def render_png(scene, destination, configuration_hash=None):
    sidecar = destination.with_suffix(".frame.json")
    if configuration_hash and destination.is_file() and sidecar.is_file():
        existing = json.loads(sidecar.read_text(encoding="utf-8"))
        if existing.get("configuration_hash") != configuration_hash:
            raise ValueError(f"Existing RGB belongs to a different render configuration: {destination}")
        if existing.get("sha256") != sha256(destination):
            raise ValueError(f"Existing RGB checksum mismatch: {destination}")
        existing["reused_existing"] = True
        return existing
    started = time.perf_counter()
    scene.render.filepath = str(destination)
    bpy.ops.render.render(write_still=True, scene=scene.name)
    if not destination.is_file():
        raise RuntimeError(f"Blender did not write the requested image: {destination}")
    result = {
        "path": str(destination), "sha256": sha256(destination),
        "seconds": round(time.perf_counter() - started, 3),
        "camera": scene.camera.name,
        "camera_matrix_world": matrix(scene.camera.matrix_world),
    }
    if configuration_hash:
        result["configuration_hash"] = configuration_hash
        sidecar.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def import_donor_objects(scene, donor, requested):
    """Append selected public meshes and repair only their external image paths."""
    old_images = {image.as_pointer() for image in bpy.data.images}
    with bpy.data.libraries.load(str(donor), link=False) as (available, imported):
        absent = set(requested) - set(available.objects)
        if absent:
            raise ValueError(f"Requested donor objects are absent: {sorted(absent)}")
        imported.objects = list(requested)
    objects = {}
    for source_name, obj in zip(requested, imported.objects, strict=True):
        if obj is None:
            raise ValueError(f"Could not append {source_name}")
        scene.collection.objects.link(obj)
        objects[source_name] = obj
    relinks = []
    for image in bpy.data.images:
        if image.as_pointer() in old_images or image.source != "FILE":
            continue
        original = image.filepath
        if image.packed_file is not None:
            relinks.append({"image": image.name, "packed": True, "source_path": original})
            continue
        normalized = original.replace("\\", "/")
        relative = normalized[2:] if normalized.startswith("//") else normalized
        candidate = (donor.parent / relative).resolve()
        if not candidate.is_file():
            existing = Path(bpy.path.abspath(original))
            if existing.is_file():
                candidate = existing.resolve()
            else:
                matches = list(donor.parent.rglob(Path(relative).name))
                if len(matches) != 1:
                    raise ValueError(f"Donor image cannot be resolved uniquely: {original}")
                candidate = matches[0].resolve()
        image.filepath = str(candidate)
        relinks.append({
            "image": image.name, "source_path": original,
            "resolved_path": str(candidate), "exists": candidate.is_file(),
        })
    bpy.context.view_layer.update()
    return objects, relinks


def bounds_for_objects(objects):
    bounds = [world_bounds(obj) for obj in objects]
    bounds = [item for item in bounds if item is not None]
    if not bounds:
        raise ValueError("A fixture needs at least one mesh with nonempty bounds")
    low = Vector(tuple(min(item["min"][axis] for item in bounds) for axis in range(3)))
    high = Vector(tuple(max(item["max"][axis] for item in bounds) for axis in range(3)))
    return {"min": vector(low), "max": vector(high), "center": vector((low + high) / 2),
            "dimensions": vector(high - low)}


def set_fixture(objects, originals, spot, yaw_degrees=0, anchor_offset=0):
    original_bounds = bounds_for_objects(objects)
    center = Vector(original_bounds["center"])
    bottom_center = Vector((center.x, center.y, original_bounds["min"][2]+anchor_offset))
    from mathutils import Matrix
    transform = (Matrix.Translation(Vector(spot))
                 @ Matrix.Rotation(math.radians(yaw_degrees), 4, "Z")
                 @ Matrix.Translation(-bottom_center))
    for obj in objects:
        obj.matrix_world = transform @ originals[obj.name]
    bpy.context.view_layer.update()
    return transform


def projected_bounds(scene, camera, objects):
    points = [obj.matrix_world @ Vector(corner) for obj in objects
              if obj.type == "MESH" for corner in obj.bound_box]
    projected = [world_to_camera_view(scene, camera, point) for point in points]
    positive = [point for point in projected if point.z > 0]
    if not positive:
        return {"in_front": False}
    return {
        "in_front": len(positive) == len(projected),
        "x": [min(float(point.x) for point in positive), max(float(point.x) for point in positive)],
        "y_top": [1 - max(float(point.y) for point in positive), 1 - min(float(point.y) for point in positive)],
    }


def aim_camera(scene, camera, specification, focus):
    # Optional physical tilt/aim toward a detail. Keep the orbit centre and
    # explicit camera location unchanged; this is not an RGB crop or resize.
    aim_focus = focus
    if "focus_offset_m" in specification:
        offset = specification["focus_offset_m"]
        if (not isinstance(offset, (list, tuple)) or len(offset) != 3
                or any(not isinstance(value, (int, float)) or not math.isfinite(value)
                       for value in offset)):
            raise ValueError("focus_offset_m must contain three finite world-space metres")
        aim_focus = focus + Vector(offset)
    camera.data.lens = float(specification.get("lens_mm", 24))
    camera.data.sensor_width = 36
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.dof.use_dof = False
    if "location" in specification:
        location = Vector(specification["location"])
    else:
        yaw = math.radians(float(specification.get("yaw_deg", 0)))
        elevation = math.radians(float(specification.get("elevation_deg", 20)))
        distance = float(specification["distance_m"])
        direction = Vector((math.cos(yaw) * math.cos(elevation),
                            math.sin(yaw) * math.cos(elevation), math.sin(elevation)))
        location = focus + direction * distance
    point_camera(camera, location, aim_focus)
    scene.camera = camera
    bpy.context.view_layer.update()
    # A small physical aim offset models handheld framing, without image warps.
    horizontal_center = float(specification.get("target_center_x", 0.5))
    distance = (aim_focus - location).length
    width = 2 * distance * math.tan(camera.data.angle_x / 2)
    right = camera.rotation_euler.to_matrix() @ Vector((1, 0, 0))
    aim = aim_focus + right * ((0.5 - horizontal_center) * width)
    point_camera(camera, location, aim)
    bpy.context.view_layer.update()
    return {"location": vector(location), "focus": vector(aim), "lens_mm": camera.data.lens,
            "matrix_world": matrix(camera.matrix_world)}


def camera_ground(scene, camera):
    graph = bpy.context.evaluated_depsgraph_get()
    hit, point, normal, _, obj, _ = scene.ray_cast(
        graph, camera.location-Vector((0,0,0.02)), Vector((0,0,-1)))
    result = {"hit": hit, "ground_object": obj.name if hit else None,
              "ground_point": vector(point) if hit else None,
              "clearance_m": float(camera.location.z-point.z) if hit else None}
    if hit and camera.location.z-point.z <= 0.1:
        raise ValueError(f"Camera is not above the scene floor: {result}")
    return result


def checkpoint(output, manifest, target, stage):
    manifest["targets"] = [item for item in manifest["targets"] if item["id"] != target["id"]]
    manifest["targets"].append(target)
    path = output / ("preflight.json" if manifest.get("preflight_only") else "manifest.json")
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    temporary.replace(path)
    frames = sum(len(item["registration"])+sum(len(query["frames"]) for query in item["queries"])
                 for item in manifest["targets"])
    (output/"render_progress.json").write_text(json.dumps({
        "complete": manifest["render_complete"], "last_target": target["id"],
        "stage": stage, "manifest_frame_entries": frames,
        "configuration_hash": manifest["scene"]["configuration_hash"],
    }, indent=2), encoding="utf-8")


def illumination_state(scene):
    return {
        "world": scene.world, "exposure": scene.view_settings.exposure,
        "lights": [(obj, obj.data.energy, tuple(obj.data.color))
                   for obj in scene.objects if obj.type == "LIGHT"],
        "backgrounds": [(node, node.inputs["Strength"].default_value)
                        for world in bpy.data.worlds if world.use_nodes
                        for node in world.node_tree.nodes if node.type == "BACKGROUND"],
    }


def create_fixture_light(scene, spot):
    data = bpy.data.lights.new("AuditFixturePractical", "AREA")
    data.shape = "DISK"
    data.size = 1.5
    obj = bpy.data.objects.new("AuditFixturePractical", data)
    scene.collection.objects.link(obj)
    obj.location = Vector(spot) + Vector((1.5, -1.5, 3.8))
    point_camera(obj, obj.location, Vector(spot) + Vector((0, 0, 0.6)))
    data.color = (1.0, 0.73, 0.48)
    data.energy = 0
    return obj


def apply_illumination(scene, state, profile, fixture_light):
    scene.world = bpy.data.worlds[profile["world"]] if profile.get("world") else state["world"]
    scene.view_settings.exposure = float(profile.get("exposure", state["exposure"]))
    for node, strength in state["backgrounds"]:
        node.inputs["Strength"].default_value = strength * float(profile.get("world_scale", 1))
    for obj, energy, color in state["lights"]:
        factor = profile.get("sun_scale", 1) if obj.data.type == "SUN" else profile.get("lights_scale", 1)
        obj.data.energy = energy * float(factor)
        obj.data.color = profile.get("sun_color", color) if obj.data.type == "SUN" else color
    fixture_light.data.energy = float(profile.get("practical_energy_w", 0))


def create_fog(scene, spot):
    bpy.ops.mesh.primitive_cube_add(size=2, location=Vector(spot) + Vector((0, 0, 3)))
    obj = bpy.context.object
    obj.name = "AuditLightFogVolume"
    obj.scale = (12, 12, 5)
    material = bpy.data.materials.new("AuditLightFogVolume")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    scatter = nodes.new("ShaderNodeVolumeScatter")
    scatter.inputs["Color"].default_value = (0.85, 0.88, 0.9, 1)
    scatter.inputs["Density"].default_value = 0
    scatter.inputs["Anisotropy"].default_value = 0.15
    output_node = nodes.new("ShaderNodeOutputMaterial")
    material.node_tree.links.new(scatter.outputs["Volume"], output_node.inputs["Volume"])
    obj.data.materials.append(material)
    obj.hide_render = True
    return obj, scatter


def fit_initial_camera(scene, camera, objects, focus, spot, setup):
    lens = float(setup.get("lens_mm", 24))
    yaw = float(setup.get("front_azimuth_deg", 0))
    eye = spot.z + float(setup.get("initial_eye_height_m", 1.4))
    angle = math.radians(yaw)
    wanted = float(setup.get("frame_fraction", 0.48))
    low, high = 0.3, 30.0
    for _ in range(22):
        horizontal = (low + high) / 2
        location = [focus.x + math.cos(angle)*horizontal,
                    focus.y + math.sin(angle)*horizontal, eye]
        aim_camera(scene, camera, {"location": location, "lens_mm": lens,
                                  "target_center_x": 0.52}, focus)
        bounds = projected_bounds(scene, camera, objects)
        extent = max(bounds["x"][1]-bounds["x"][0], bounds["y_top"][1]-bounds["y_top"][0])
        if extent > wanted:
            low = horizontal
        else:
            high = horizontal
    horizontal = high
    difference = eye-focus.z
    return {"distance_m": math.hypot(horizontal, difference), "yaw_deg": yaw,
            "elevation_deg": math.degrees(math.atan2(difference, horizontal)), "lens_mm": lens}


def expand_camera_protocol(base, setup):
    """Define every camera before classification, using only scene framing."""
    pitch_range = float(setup.get("pitch_range_deg", 18))
    yaw_steps = [0, 6, 12, 18, 24, 30, 24, 18, 12, 6, 0, -6, -12, -18, -24, -30, -24, -18, -12, -6, 0]
    pitch_steps = [pitch_range/3, pitch_range*2/3, pitch_range, pitch_range*2/3,
                   pitch_range/3, 0, -pitch_range/3, -pitch_range*2/3,
                   -pitch_range, -pitch_range*2/3, -pitch_range/3, 0]
    poses = [(yaw, 0) for yaw in yaw_steps] + [(0, pitch) for pitch in pitch_steps]
    registration = []
    for index, (yaw, pitch) in enumerate(poses):
        pose = dict(base)
        pose.update(yaw_deg=base["yaw_deg"]+yaw, elevation_deg=base["elevation_deg"]+pitch,
                    target_center_x=0.52 if index == 0 else 0.44)
        registration.append({"camera": pose, "lighting": "day", "timestamp": index*0.4})

    def frames(angles, lighting, distance_scale=1, replay=False):
        result = []
        for index, angle in enumerate(angles):
            pose = dict(base)
            pose.update(yaw_deg=base["yaw_deg"]+angle,
                        distance_m=base["distance_m"]*distance_scale,
                        target_center_x=(0.49, 0.45, 0.47, 0.44)[index])
            if replay:
                pose["distance_m"] = min(1.2, base["distance_m"])
            result.append({"camera": pose, "lighting": lighting, "timestamp": index*0.4})
        return result

    queries = [
        {"id": "near_day", "label": "same_instance", "condition": "near_day",
         "frames": frames([3, 7, 11, 16], "day")},
        {"id": "far_day", "label": "same_instance", "condition": "far_day",
         "frames": frames([35, 40, 45, 50], "day")},
        {"id": "distance_day", "label": "same_instance", "condition": "distance_day",
         "frames": frames([2, 8, 14, 20], "day", 1.3)},
    ]
    for lighting in ("dusk", "night_lit", "light_fog"):
        queries.append({"id": lighting, "label": "same_instance", "condition": lighting,
                        "frames": frames([4, 9, 15, 21], lighting)})
    for label in ("target_absent", "different_instance", "print_replay", "screen_replay"):
        queries.append({"id": label, "label": label, "condition": label,
                        "frames": frames([3, 7, 11, 16], "day", replay=label.endswith("replay"))})
    queries.append({"id": "exact_rgb_repeat", "label": "replay", "condition": "exact_rgb_repeat",
                    "frames": [{"timestamp": index*0.4} for index in range(4)]})
    return registration, queries


def create_billboard(scene, target_id, rgb_path, roi, initial_camera, target_focus, mode, output):
    x, y, span_x, span_y = roi
    replay_dir = output / "replay_textures"
    replay_dir.mkdir(exist_ok=True)
    crop_path = replay_dir / f"{target_id}_{mode}.png"
    python = Path.home()/".venvs/final_project/bin/python"
    subprocess.run([str(python), str(Path(__file__).with_name("crop_3d_replay_texture.py")),
                    str(rgb_path), str(crop_path), *[str(value) for value in roi]], check=True)
    image = bpy.data.images.load(str(crop_path), check_existing=False)
    crop_width, crop_height = image.size
    initial_location = Vector(initial_camera["location"])
    from mathutils import Matrix
    camera_matrix = Matrix(initial_camera["matrix_world"])
    forward = camera_matrix.to_3x3() @ Vector((0, 0, -1))
    distance = min(1.2, (Vector(target_focus) - initial_location).length)
    center = initial_location + forward * distance
    fov_x = 2 * math.atan(36 / (2 * initial_camera["lens_mm"]))
    plane_width = 2 * distance * math.tan(fov_x / 2) * span_x
    plane_height = plane_width * crop_height / crop_width
    mesh = bpy.data.meshes.new(f"AuditReplay_{target_id}_{mode}")
    mesh.from_pydata([(-plane_width/2, -plane_height/2, 0),
                      (plane_width/2, -plane_height/2, 0),
                      (plane_width/2, plane_height/2, 0),
                      (-plane_width/2, plane_height/2, 0)], [], [(0,1,2,3)])
    mesh.uv_layers.new()
    for index, coordinate in enumerate(((0,0), (1,0), (1,1), (0,1))):
        mesh.uv_layers.active.data[index].uv = coordinate
    obj = bpy.data.objects.new(mesh.name, mesh)
    scene.collection.objects.link(obj)
    obj.matrix_world = camera_matrix.copy()
    obj.location = center
    material = bpy.data.materials.new(mesh.name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    output_node = nodes.new("ShaderNodeOutputMaterial")
    if mode == "screen_replay":
        surface = nodes.new("ShaderNodeEmission")
        surface.inputs["Strength"].default_value = 1
        material.node_tree.links.new(texture.outputs["Color"], surface.inputs["Color"])
    else:
        surface = nodes.new("ShaderNodeBsdfDiffuse")
        surface.inputs["Roughness"].default_value = 0.8
        material.node_tree.links.new(texture.outputs["Color"], surface.inputs["Color"])
    material.node_tree.links.new(surface.outputs[0], output_node.inputs["Surface"])
    obj.data.materials.append(material)
    return obj, {"crop_rgb": str(crop_path.relative_to(output)),
                 "crop_sha256": sha256(crop_path), "world_center": vector(center),
                 "world_dimensions": [plane_width, plane_height, 0], "physical_plane": True}


def render_plan(scene, args):
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    spot = Vector(plan["fixture_spot"])
    requested = sorted({name for target in plan["targets"]
                        for name in target["object_names"] + target.get("replacement_object_names", [])})
    donor = Path(plan["donor_blend"]).resolve()
    imported, relinks = import_donor_objects(scene, donor, requested)
    originals = {obj.name: obj.matrix_world.copy() for obj in imported.values()}
    for obj in imported.values():
        obj.hide_render = True
    camera_data = bpy.data.cameras.new("AuditCaptureCamera")
    camera = bpy.data.objects.new("AuditCaptureCamera", camera_data)
    scene.collection.objects.link(camera)
    camera_data.clip_start = 0.02
    camera_data.clip_end = 500
    scene.camera = camera
    state = illumination_state(scene)
    practical = create_fixture_light(scene, spot)
    fog_object, fog_shader = create_fog(scene, spot)
    manifest = {
        "schema_version": 1, "render_complete": False, "preflight_only": args.preflight,
        "registration_roi": plan.get("registration_roi", [0.2,0.2,0.6,0.6]),
        "scene": {
            "name": plan["name"], "assets": plan["assets"], "renderer": bpy.app.version_string,
            "background_blend": str(args.blend), "background_sha256": sha256(args.blend),
            "donor_blend": str(donor), "donor_sha256": sha256(donor),
            "plan_sha256": sha256(args.plan), "render_device": configure_cycles(scene, args),
            "width": args.width, "height": args.height, "samples": args.samples,
            "texture_limit": args.texture_limit, "seed": args.seed, "donor_image_relinks": relinks,
            "scope": "Public 3D fixtures in an outdoor 3D background, not real phone input",
        }, "targets": [],
    }
    configuration = {
        "plan_sha256": sha256(args.plan), "script_sha256": sha256(Path(__file__)),
        "crop_helper_sha256": sha256(Path(__file__).with_name("crop_3d_replay_texture.py")),
        "background_sha256": manifest["scene"]["background_sha256"],
        "donor_sha256": manifest["scene"]["donor_sha256"], "scene_name": scene.name,
        "blender": bpy.app.version_string, "device": args.device, "samples": args.samples,
        "width": args.width, "height": args.height, "texture_limit": args.texture_limit, "seed": args.seed,
    }
    configuration_hash = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()
    manifest["scene"]["configuration"] = configuration
    manifest["scene"]["configuration_hash"] = configuration_hash
    for target in plan["targets"]:
        group = [imported[name] for name in target["object_names"]]
        for obj in imported.values():
            obj.matrix_world = originals[obj.name].copy()
            obj.hide_render = True
        transform = set_fixture(group, originals, spot, target.get("fixture_yaw_deg", 0),
                                target.get("fixture_anchor_offset_m", 0))
        for obj in group:
            obj.hide_render = False
        focus = Vector(bounds_for_objects(group)["center"])
        if "registration" not in target:
            base = fit_initial_camera(scene, camera, group, focus, spot, target.get("camera_setup", {}))
            target["resolved_camera_setup"] = base
            target["registration"], target["queries"] = expand_camera_protocol(base, target.get("camera_setup", {}))
        target_output = {"id": target["id"], "object_names": target["object_names"],
                         "fixture_transform": matrix(transform), "fixture_bounds": bounds_for_objects(group),
                         "registration": [], "queries": []}
        registration = target["registration"][:1] if args.preflight else target["registration"]
        for index, frame in enumerate(registration):
            profile = plan["lighting"][frame.get("lighting", "day")]
            apply_illumination(scene, state, profile, practical)
            fog_object.hide_render = float(profile.get("fog_density", 0)) <= 0
            fog_shader.inputs["Density"].default_value = float(profile.get("fog_density", 0))
            pose = aim_camera(scene, camera, frame["camera"], focus)
            if camera.location.z <= spot.z + 0.1:
                raise ValueError(f"Camera below the fixture ground in {target['id']}/registration/{index}")
            destination = args.output / "rgb" / target["id"] / "registration" / f"{index:03d}.png"
            destination.parent.mkdir(parents=True, exist_ok=True)
            ground = camera_ground(scene, camera)
            result = render_png(scene, destination, configuration_hash)
            result.update(path=str(destination.relative_to(args.output)), timestamp=frame.get("timestamp", index*0.4),
                          camera_pose=pose, target_bbox_gt=projected_bounds(scene, camera, group), camera_ground_gt=ground)
            target_output["registration"].append(result)
            if (index+1)%10 == 0 or index+1 == len(registration):
                checkpoint(args.output, manifest, target_output, f"registration/{index}")
        if args.preflight:
            (args.output / "preflight.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            (args.output / "resolved_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
            continue
        initial_camera = target_output["registration"][0]["camera_pose"]
        for query in target["queries"]:
            query_output = {key: value for key, value in query.items() if key != "frames"}
            query_output["frames"] = []
            replacement = []
            billboard = None
            query_focus = focus.copy()
            if query["label"] != "same_instance":
                for obj in group:
                    obj.hide_render = True
            if query["label"] == "different_instance":
                replacement = [imported[name] for name in target["replacement_object_names"]]
                for obj in replacement:
                    obj.matrix_world = originals[obj.name].copy()
                set_fixture(replacement, originals, spot)
                for obj in replacement:
                    obj.hide_render = False
            if query["label"] in ("print_replay", "screen_replay"):
                billboard, billboard_metadata = create_billboard(
                    scene, target["id"], args.output / target_output["registration"][0]["path"],
                    manifest["registration_roi"], initial_camera, focus, query["label"], args.output)
                query_output["billboard_gt"] = billboard_metadata
                query_focus = Vector(billboard_metadata["world_center"])
            for index, frame in enumerate(query["frames"]):
                if query["label"] == "replay":
                    result = dict(target_output["registration"][0])
                    result["timestamp"] = frame.get("timestamp", index*0.4)
                    result["repeated_registration_rgb"] = True
                else:
                    profile = plan["lighting"][frame.get("lighting", "day")]
                    apply_illumination(scene, state, profile, practical)
                    fog_object.hide_render = float(profile.get("fog_density", 0)) <= 0
                    fog_shader.inputs["Density"].default_value = float(profile.get("fog_density", 0))
                    scene.cycles.volume_bounces = 1 if not fog_object.hide_render else 0
                    pose = aim_camera(scene, camera, frame["camera"], query_focus)
                    if camera.location.z <= spot.z + 0.1:
                        raise ValueError(f"Camera below fixture ground in {target['id']}/{query['id']}/{index}")
                    destination = args.output / "rgb" / target["id"] / query["id"] / f"{index:03d}.png"
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    ground = camera_ground(scene, camera)
                    result = render_png(scene, destination, configuration_hash)
                    result.update(path=str(destination.relative_to(args.output)), timestamp=frame.get("timestamp", index*0.4),
                                  camera_pose=pose, target_bbox_gt=projected_bounds(scene, camera, group), camera_ground_gt=ground)
                query_output["frames"].append(result)
            target_output["queries"].append(query_output)
            for obj in replacement:
                obj.hide_render = True
            if billboard is not None:
                bpy.data.objects.remove(billboard, do_unlink=True)
            for obj in group:
                obj.hide_render = False
            checkpoint(args.output, manifest, target_output, query["id"])
    name = "preflight.json" if args.preflight else "manifest.json"
    manifest["render_complete"] = True
    (args.output / name).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    checkpoint(args.output, manifest, target_output, "completed")
    return args.output / name


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blend", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--scene", help="Use this named scene from the public blend file")
    parser.add_argument("--plan", type=Path, help="Fixture and fixed-camera plan JSON")
    parser.add_argument("--preflight", action="store_true", help="Render only the first registration view for plan review")
    parser.add_argument("--device", choices=("AUTO", "OPTIX", "CUDA", "CPU"), default="AUTO")
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--height", type=int, default=640)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--texture-limit", type=int, choices=(128, 256, 512, 1024, 2048, 4096), default=2048)
    parser.add_argument("--seed", type=int, default=5671)
    parser.add_argument("--camera", help="Use this source scene camera for the preview")
    parser.add_argument("--wide-preview", action="store_true")
    parser.add_argument("--inventory-only", action="store_true")
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return parser.parse_args(arguments)


def main():
    args = parse_args()
    args.blend = args.blend.resolve()
    args.output = args.output.resolve()
    if not args.output.is_relative_to(WORKSPACE):
        raise ValueError("Render output must remain inside the current Windows workspace")
    if not args.blend.is_file():
        raise FileNotFoundError(args.blend)
    args.output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(args.blend), load_ui=False, use_scripts=False)
    scene = bpy.data.scenes.get(args.scene) if args.scene else bpy.context.scene
    if scene is None:
        raise ValueError(f"No scene named {args.scene}")
    if bpy.context.window is not None:
        bpy.context.window.scene = scene
    inspected = inventory(scene)
    metadata = {
        "input_scene": str(args.blend), "scene_sha256": sha256(args.blend),
        "blender_version": bpy.app.version_string, "autoexec_disabled": True,
        "scope": "Public 3D scene synthetic test input; not real phone capture or submission demonstration",
        "inventory": inspected,
    }
    output_json = args.output / "scene_inventory.json"
    output_json.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.plan:
        args.plan = args.plan.resolve()
        result = render_plan(scene, args)
        print(json.dumps({"plan_output": str(result), "preflight_only": args.preflight}))
        return
    if args.inventory_only:
        metadata["render_device"] = configure_cycles(scene, args)
        output_json.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"inventory": str(output_json), "counts": inspected["counts"],
                          "render_device": metadata["render_device"]}))
        return
    if args.camera:
        selected = scene.objects.get(args.camera)
        if selected is None or selected.type != "CAMERA":
            raise ValueError(f"No source camera named {args.camera}")
        scene.camera = selected
    elif args.wide_preview or scene.camera is None:
        make_wide_camera(scene)
    metadata["render_device"] = configure_cycles(scene, args)
    metadata["render_settings"] = {
        "width": args.width, "height": args.height, "samples": args.samples,
        "texture_limit": args.texture_limit,
    }
    metadata["preview"] = render_png(scene, args.output / "preview.png")
    output_json.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"inventory": str(output_json), "preview": metadata["preview"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
