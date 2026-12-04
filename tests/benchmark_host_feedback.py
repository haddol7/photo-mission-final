"""Follow enrollment arrows on an RGB camera lattice, then use freshly serialized targets."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import cv2

from benchmark_rendered_scene import engine_source_hashes, file_hash, image_at, load_engine
from benchmark_viewpoint_guidance import trial


def verify_enrollments(engine, enrollments, host_manifest, member_manifest, member_poses):
    """Use independent member RGB. Failed host enrollments remain in the denominator."""
    data = json.loads(member_manifest.read_text())
    poses = [tuple(pair) for pair in json.loads(member_poses.read_text())]
    host_data = json.loads(host_manifest.read_text())
    host_hashes = {frame['sha256'] for obj in host_data['targets']
                   for query in obj['queries'] for frame in query['frames']}
    host_pixels = {hashlib.sha256(image_at(host_manifest.parent, frame)).digest()
                   for obj in host_data['targets'] for query in obj['queries'] for frame in query['frames']}
    results = []
    for obj in data['targets']:
        hosts = [r for r in enrollments if r['target'] == obj['id']]
        banks = [engine.Target.decode(Path(r['artifact']).read_bytes()) if 'artifact' in r else None for r in hosts]
        for query in obj['queries']:
            frames = {}
            for pose, item in zip(poses, query['frames'], strict=True):
                assert file_hash(member_manifest.parent / item['path']) == item['sha256']
                assert item['sha256'] not in host_hashes
                image = image_at(member_manifest.parent, item)
                assert hashlib.sha256(image).digest() not in host_pixels
                frames[pose] = image, item['sha256']
            labels = [query['label']]
            if query['label'] == 'same_instance':
                labels.append('frozen_rgb')
            for label in labels:
                for host, bank in zip(hosts, banks, strict=True):
                    for start in ([(0, 0), (36, 18)] if label == 'same_instance' else [(0, 0)]):
                        observed = (trial(engine, bank, 'adaptive', start, frames,
                                          [i * .4 for i in range(6)], label == 'frozen_rgb')
                                    if bank is not None else dict(status='unregistered', trace=[]))
                        results.append(dict(target=obj['id'], host_start=host['start'], start=start,
                                            label=label, light=query['condition'], **observed))
    return results


def enroll(engine, frames, start, region, budget, steps, pace=None):
    cv2.setRNGSeed(5671)
    state = engine.Registration()
    state.set_region(tuple(region))
    pose = start
    trace = []
    for index in range(budget):
        image, digest = frames[pose]
        guide = state.observe(image, index * .4)
        stride = (2 * pace.scale(guide, index * .4)) if pace else 1
        trace.append(dict(pose=pose, rgb=digest, views=guide.captured_views,
                          direction=guide.direction, stride=stride, reason=guide.reason, ready=guide.ready))
        if guide.ready:
            break
        dx, dy = steps.get(guide.direction, (0, 0))
        proposed = pose[0] + stride * dx, pose[1] + stride * dy
        if proposed in frames:
            pose = proposed
    return state.finish(), trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('manifest', 'poses', 'edge', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--starts', default='0,0;36,9;-12,9')
    parser.add_argument('--budget', type=int, default=18)
    parser.add_argument('--member', type=Path, nargs=2, metavar=('MANIFEST', 'POSES'))
    parser.add_argument('--adaptive-pace', action='store_true', help='Start at two grid steps; obey the Edge slow cue')
    args = parser.parse_args()
    cv2.setNumThreads(1)
    engine, _ = load_engine(args.edge.resolve(), 'host_feedback')
    if args.adaptive_pace:
        sys.path.insert(0, str(args.edge.resolve()))
        from transport import RegistrationPace
    data = json.loads(args.manifest.read_text())
    poses = [tuple(pair) for pair in json.loads(args.poses.read_text())]
    xs, ys = (sorted({pose[i] for pose in poses}) for i in (0, 1))
    dx, dy = xs[1] - xs[0], ys[1] - ys[0]
    steps = {'left': (-dx, 0), 'right': (dx, 0), 'up': (0, dy), 'down': (0, -dy)}
    starts = [tuple(map(int, pair.split(','))) for pair in args.starts.split(';')]
    args.output.mkdir(parents=True, exist_ok=True)
    result = dict(source=engine_source_hashes(args.edge), budget=args.budget, rows=[])
    if args.adaptive_pace:
        result['transport_sha256'] = file_hash(args.edge / 'transport.py')
    for target in data['targets']:
        query = next(q for q in target['queries'] if q['label'] == 'same_instance' and q['condition'] == 'day')
        frames = {}
        for pose, item in zip(poses, query['frames'], strict=True):
            path = args.manifest.parent / item['path']
            assert file_hash(path) == item['sha256']
            frames[pose] = image_at(args.manifest.parent, item), item['sha256']
        for index, start in enumerate(starts):
            pace = RegistrationPace() if args.adaptive_pace else None
            outcome, trace = enroll(engine, frames, start, data['registration_roi'], args.budget, steps, pace)
            row = dict(target=target['id'], start=start, status=outcome.status, trace=trace)
            if outcome.status == 'registered':
                path = args.output / str(index) / (target['id'] + '.target')
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(outcome.target)
                engine.Target.decode(outcome.target)
                row.update(artifact=str(path), sha256=hashlib.sha256(outcome.target).hexdigest())
            result['rows'].append(row)
            print(target['id'], start, [f"{t['direction']}:{t['views']}" for t in trace], outcome.status, flush=True)
            (args.output / 'results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    if args.member:
        result['verification'] = verify_enrollments(engine, result['rows'], args.manifest, *args.member)
        (args.output / 'results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
