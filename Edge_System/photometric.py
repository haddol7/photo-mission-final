"""Photometric checks of learned, geometrically aligned RGB object patches."""
import cv2,numpy as np
from matching import supported_cells

def photometric_support(first,second,start,end,matrix,radius=4, *, aligned_region=None):
    rows,cols=first.image.shape[:2]
    qr,qc=second.image.shape[:2]
    gray0=cv2.cvtColor(first.image,cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray1=cv2.cvtColor(second.image,cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray0[first.mask==0]=np.median(gray0[first.mask>0])
    gray1[second.mask==0]=np.median(gray1[second.mask>0])
    offsets=np.stack(np.meshgrid(np.arange(-radius,radius+1),np.arange(-radius,radius+1)),axis=-1).astype(np.float32)
    values=[];deviations=[]
    aligned_patches=[]
    aligned_correlations=[]
    for a,b in zip(start,end):
        grid=(offsets+a*np.array([cols,rows])).astype(np.float32)
        p0=cv2.remap(gray0,grid[...,0],grid[...,1],cv2.INTER_LINEAR)
        m0=cv2.remap(first.mask,grid[...,0],grid[...,1],cv2.INTER_NEAREST)>0
        normalized=(grid/np.array([cols,rows])).reshape(-1,1,2).astype(np.float32)
        expected=cv2.perspectiveTransform(normalized,matrix).reshape(grid.shape)
        center=cv2.perspectiveTransform(a.astype(np.float32).reshape(1,1,2),matrix).reshape(2)
        expected+=(b-center)
        qgrid=(expected*np.array([qc,qr])).astype(np.float32)
        p1=cv2.remap(gray1,qgrid[...,0],qgrid[...,1],cv2.INTER_LINEAR)
        m1=cv2.remap(second.mask,qgrid[...,0],qgrid[...,1],cv2.INTER_NEAREST)>0
        valid=m0&m1
        if valid.mean()<.75:continue
        x,y=p0[valid],p1[valid]
        x=x-x.mean();y=y-y.mean()
        sd=float(x.std())
        if sd<6 or y.std()<3:continue
        ncc=float(np.dot(x,y)/max(1e-8,np.linalg.norm(x)*np.linalg.norm(y)))
        values.append(ncc);deviations.append(sd)
        if aligned_region is not None and np.linalg.norm((b-center)*[qc,qr]) <= radius:
            aligned_correlations.append(ncc)
            if ncc >= .8:
                aligned_patches.append(a)
    result = {'informative_patches':len(values),'correlations':values,'reference_contrast':deviations,
            'median_ncc':float(np.median(values)) if values else None,
            'ncc_ge_06_fraction':float(np.mean(np.array(values)>=.6)) if values else None,
            'ncc_ge_08_fraction':float(np.mean(np.array(values)>=.8)) if values else None}
    if aligned_region is not None:
        points = np.asarray(aligned_patches, dtype=np.float32).reshape(-1, 2)
        result.update(aligned_patches=len(points), aligned_cells=supported_cells(points, aligned_region),
                      aligned_median_ncc=float(np.median(aligned_correlations)) if aligned_correlations else None)
    return result
