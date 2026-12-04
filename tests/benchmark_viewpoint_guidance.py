"""Closed-loop RGB capture on a rendered camera lattice. Directions choose the *next* frame."""
import argparse
import json
import sys
from pathlib import Path

import cv2
from benchmark_rendered_scene import engine_source_hashes, file_hash, image_at, load_engine


STARTS = [(0, 0), (24, 9), (-12, 9), (48, 0)]
STEPS = {'left': (-12, 0), 'right': (12, 0), 'up': (0, 9), 'down': (0, -9)}
SAMPLES = 6


def trial(engine, target, mode, pose, frames, timestamps, frozen):
    cv2.setRNGSeed(5671)
    observer = engine.Verification(target)
    first_pose = pose
    trace = []
    for index, time in enumerate(timestamps):
        pixel_pose = first_pose if frozen else pose
        image, digest = frames[pixel_pose]
        guide = observer.observe(image, time)
        action = guide.direction
        if mode == 'unguided':
            action = ('right', 'left')[index % 2]
        elif mode == 'fixed_diagonal':
            action = ('right', 'up')[index % 2]
        lane = observer.primary
        spatial = lane.spatial_metrics[-1] if lane.spatial_metrics else {}
        trace.append(dict(pose=pose, rgb_sha256=digest, action=action, arrow=guide.direction,
                          reason=guide.reason, ready=bool(guide.ready), matched=lane.currently_matched,
                          low_light=lane.current_low_light, inliers=lane.last_geometry.inliers if lane.last_geometry else 0,
                          tracks=spatial.get('foreground_tracks'), off_plane=spatial.get('off_plane')))
        if guide.ready:
            break
        # Physical motion budget independent of object, label, light and policy.
        dx, dy = STEPS.get(action, (0, 0))
        requested = (pose[0]+dx, pose[1]+dy)
        if requested in frames:
            pose = requested
    result = observer.finish()
    assert bool(trace[-1]['ready']) == (result.status == 'approved')
    return dict(status=result.status, trace=trace)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path)
    parser.add_argument('poses', type=Path)
    parser.add_argument('target', type=Path, help='Serialized public Registration output, named for fixture target')
    parser.add_argument('edge', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--mode', choices=('unguided','previous','adaptive','fixed_diagonal'), required=True)
    parser.add_argument('--cases', choices=('normal','negative'), required=True)
    parser.add_argument('--reserved', action='store_true', help='Use starting poses outside the four development starts')
    args = parser.parse_args()
    if sys.platform != 'linux' or sys.base_prefix == sys.prefix:
        parser.error('Use the WSL project virtual environment')
    cv2.setNumThreads(1)
    fixture = json.loads(args.fixture.read_text())
    poses = [tuple(p) for p in json.loads(args.poses.read_text())]
    spec = next(t for t in fixture['targets'] if t['id'] == args.target.stem)
    engine,_ = load_engine(args.edge.resolve(),'feedback_'+args.mode)
    source = engine_source_hashes(args.edge)
    target = engine.Target.decode(args.target.read_bytes())
    rows = []
    for query in spec['queries']:
        real = query['label'] == 'same_instance'
        if not real and args.cases == 'normal':
            continue
        # A motionless replay of genuine RGB is an additional negative control.
        frozen = real and args.cases == 'negative'
        label = 'frozen_rgb' if frozen else query['label']
        frames = {}
        for pose, frame in zip(poses, query['frames'], strict=True):
            path = args.fixture.parent / frame['path']
            digest = file_hash(path)
            assert digest == frame['sha256']
            frames[pose] = (image_at(args.fixture.parent,frame), digest)
        starts = [(12, 0), (36, 18)] if args.reserved else STARTS
        for start in starts:
            run = trial(engine,target,args.mode,start,frames,[i*.4 for i in range(SAMPLES)],frozen)
            rows.append(dict(label=label,light=query['condition'],start=start,**run))
        print(args.mode, args.target.stem, label, query['condition'],
              [r['status'] for r in rows[-len(starts):]], flush=True)
    assert len(rows) == len(starts) * (2 if args.cases=='normal' else 8)
    assert engine_source_hashes(args.edge) == source
    args.output.write_text(json.dumps(dict(source=source,mode=args.mode,target_sha256=file_hash(args.target),
                                          configuration=fixture['scene']['configuration_hash'],frames_allowed=SAMPLES,
                                          rows=rows),ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
