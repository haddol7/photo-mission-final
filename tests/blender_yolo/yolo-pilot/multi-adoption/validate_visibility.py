"""Verify serialized proof against pixel IDs and image SHA; no recognition scores."""
import hashlib,json,statistics
from pathlib import Path
import cv2
import numpy as np
base=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_bytes())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
manifest=read(base/'manifest.json');spec=manifest['targets'][0]
raw=read(base/'detections.json')
assert raw['manifests']['yolo-pilot/multi-adoption/manifest.json']==sha(base/'manifest.json')
queries=spec['queries']
summary={'cases':len(queries),'rgb_checked':0,'mask_checked':0,'instance_records':0,'out_of_frame':0,'partial_visibility':{}}
lat=[]
cpu=[]
for q in queries:
    assert len(q['frames'])==5
    assert (q['label']=='same_instance')==(q['target_id']=='target')
    for f in q['frames']:
        p=base/f['path'];k=f['sha256']
        assert p.is_file() and sha(p)==k
        rgb=cv2.imread(str(p))
        mp=base/f['index_mask_path']
        assert sha(mp)==f['index_sha256']
        ids=np.load(mp,allow_pickle=False)['index']
        assert rgb.shape[:2]==ids.shape==(480,640)
        actual_ids=set(np.unique(ids))-{0}
        recorded_ids={ob['pass_index'] for ob in f['instances'] if ob['visible_pixels']>0}
        assert actual_ids==recorded_ids
        assert q['target_id'] is None or q['target_id'] in {ob['id'] for ob in f['instances']}
        lat.append(raw['frames'][k]['ms']);cpu.append(raw['frames'][k]['cpu_ms'])
        for ob in f['instances']:
            yy,xx=(ids==ob['pass_index']).nonzero()
            assert len(xx)==ob['visible_pixels']
            if len(xx):
                assert np.allclose(ob['visible_box'],[min(xx)/640,min(yy)/480,(max(xx)+1)/640,(max(yy)+1)/480],rtol=0,atol=1e-8)
            else:
                summary['out_of_frame']+=1
                assert ob['visible_box'] is None
            if q['scene_kind']=='partial_occlusion' and ob['id']=='target':
                summary['partial_visibility'].setdefault(q['id'],[]).append(ob['visibility_fraction'])
            summary['instance_records']+=1
        summary['rgb_checked']+=1;summary['mask_checked']+=1
summary['unique_yolo_frames']=len(raw['frames'])
summary['query_cpu_ms_median']=statistics.median(cpu)
summary['query_wall_ms_median']=statistics.median(lat)
summary['query_wall_ms_p95']=round(float(np.percentile(lat,95)),3)
summary['manifest_sha256']=sha(base/'manifest.json')
summary['detector_sha256']=sha(base/'detections.json')
summary['design_sha256']=manifest['design_sha256']
summary['clean_host_inputs']=len(read(base/'clean-host/manifest.json')['targets'][0]['registration'])
print(json.dumps(summary,indent=1))
(base/'visibility-qa.json').write_text(json.dumps(summary,indent=1))
