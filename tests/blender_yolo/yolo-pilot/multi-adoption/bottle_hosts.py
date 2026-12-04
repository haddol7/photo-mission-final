"""Try the actual enrollment UI's verification backend with two bottle reference takes."""
import json
from pathlib import Path
import sys

out = Path(__file__).resolve().parent
sys.path.insert(0, str(out.parent))
import replay as lab


def main():
    rows=[]
    for name, legacy, scene_id in [
        ("CokeBottle","everyday-objects/CokeBottle/fixture/manifest.json","glass"),
        ("WaterBottle","public-objects/WaterBottle/fixture/manifest.json","metal"),
    ]:
        source=lab.audit/legacy
        manifest=json.loads(source.read_bytes())
        spec=manifest["targets"][0]
        assert spec["id"]==name
        for f in spec["registration"]:
            assert lab.sha(source.parent/f["path"])==f["sha256"]
        target,registration=lab.enroll(lab.capture,spec,source.parent,manifest["registration_roi"],lab.SEED)
        lab.same_trace(spec["registration"],registration["trace"])
        if target:
            (out/f"bank-{name}.npz").write_bytes(target.encode())
        rows.append(dict(model=name,scene_instance_id=scene_id,manifest=legacy,manifest_sha256=lab.sha(source),
                         registration=registration))
        print(name,registration["status"],registration["reason"])
    lab.save(out/"bottle-hosts.json",dict(seed=lab.SEED,targets=rows))


if __name__=="__main__":
    main()
