"""Identify physically distinct connected surfaces in the merged donor mesh."""
import bpy,json
from pathlib import Path
import numpy as np
root=Path(__file__).resolve().parent
donors=[root.parents[1]/'everyday-objects/public-models.blend',root.parents[1]/'public-objects/public-models.blend']


def components(ob):
    mesh=ob.data
    points=np.empty(len(mesh.vertices)*3,np.float32)
    mesh.vertices.foreach_get('co',points);points=points.reshape(-1,3)
    keys=np.round(points,5)
    _,groups=np.unique(keys,axis=0,return_inverse=True)
    parents=list(range(int(np.max(groups))+1))
    def find(p):
        while p!=parents[p]:
            parents[p]=parents[parents[p]];p=parents[p]
        return p
    for e in mesh.edges:
        a,b=e.vertices
        l,r=find(groups[a]),find(groups[b]); parents[l]=r
    ids=np.array([find(i) for i in groups])
    cs=[]
    for label in np.unique(ids):
        ix=np.where(ids==label)[0]
        lo,hi=points[ix].min(axis=0),points[ix].max(axis=0)
        cs.append((len(ix),lo,hi,ix))
    return sorted(cs,key=lambda x:(-x[0],*x[1]))


if __name__=='__main__':
    data={}
    for path in donors:
        bpy.ops.wm.open_mainfile(filepath=str(path),load_ui=False,use_scripts=False)
        for name in ('Public_CokeBottle','Public_iMacPro','Public_Pepsi','Public_CokeCan','Public_WaterBottle'):
            ob=bpy.data.objects.get(name)
            if not ob:continue
            cs=components(ob)
            details=[]
            for i,(n,lo,hi,_) in enumerate(cs):
                if n<8:continue
                item=dict(i=i,n=n,lo=lo.tolist(),hi=hi.tolist(),size=(hi-lo).tolist())
                details.append(item)
                if i<16:print(name,i,n,lo.round(3),hi.round(3),(hi-lo).round(3),flush=True)
            data[name]=details
    (root/'asset-components.json').write_text(json.dumps(data,indent=1))
