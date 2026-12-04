"""Exploratory RGB-only contradiction guard for immutable registration anchor."""
import cv2
import numpy as np


def appearance_stats(reference_image,reference_mask,current_image,current_mask,matrix):
    h,w=reference_mask.shape
    ch,cw=current_mask.shape
    to_current=np.diag([cw,ch,1.]) @ matrix @ np.diag([1/w,1/h,1.])
    aligned=cv2.warpPerspective(current_image,np.linalg.inv(to_current),(w,h))
    warped_mask=cv2.warpPerspective((current_mask>0).astype(np.uint8),np.linalg.inv(to_current),(w,h),flags=cv2.INTER_NEAREST)>0
    valid=(reference_mask>0)&warped_mask
    valid=cv2.erode(valid.astype(np.uint8),np.ones((3,3),np.uint8))>0
    first=cv2.cvtColor(reference_image,cv2.COLOR_BGR2GRAY).astype(np.float32)
    second=cv2.cvtColor(aligned,cv2.COLOR_BGR2GRAY).astype(np.float32)
    # Small blur dampens subpixel interpolation; per-tile centering/scaling
    # removes exposure gain/offset without claiming unrestricted night support.
    first=cv2.GaussianBlur(first,(3,3),.7)
    second=cv2.GaussianBlur(second,(3,3),.7)
    ys,xs=np.nonzero(reference_mask)
    if not len(xs):return {'tiles':0,'correlations':[]}
    x0,x1=int(xs.min()),int(xs.max()+1);y0,y1=int(ys.min()),int(ys.max()+1)
    cols=min(8,max(1,(x1-x0)//12));rows=min(8,max(1,(y1-y0)//12))
    values=[];rows_values=[]
    for row in range(rows):
        ya,yb=round(y0+(y1-y0)*row/rows),round(y0+(y1-y0)*(row+1)/rows)
        for col in range(cols):
            xa,xb=round(x0+(x1-x0)*col/cols),round(x0+(x1-x0)*(col+1)/cols)
            mask=valid[ya:yb,xa:xb]
            if mask.size<64 or mask.mean()<.75:continue
            one=first[ya:yb,xa:xb]
            a=one[mask];a=a-a.mean();sd=float(a.std())
            if sd<15:continue
            best=-1.
            # Local translation absorbs small nonplanar warp residuals while
            # still checking the appearance of every retained object tile.
            radius=min(3,max(1,min(xb-xa,yb-ya)//8))
            for dy in range(-radius,radius+1):
                for dx in range(-radius,radius+1):
                    if ya+dy<0 or yb+dy>h or xa+dx<0 or xb+dx>w:continue
                    b=second[ya+dy:yb+dy,xa+dx:xb+dx][mask];b=b-b.mean()
                    score=float(np.dot(a,b)/max(1e-8,np.linalg.norm(a)*np.linalg.norm(b)))
                    best=max(best,score)
            values.append(best);rows_values.append({'row':row,'col':col,'ncc':best,'ref_std':sd})
    return {'tiles':len(values),'median':float(np.median(values)) if values else None,
            'lower_quartile':float(np.percentile(values,25)) if values else None,
            'bad_02':int(sum(x<.2 for x in values)),'bad_04':int(sum(x<.4 for x in values)),
            'bad_06':int(sum(x<.6 for x in values)), 'correlations':values,'tile_positions':rows_values}


def accepted(stats,threshold=.4,bad_fraction=.35):
    values=stats['correlations']
    return len(values)<4 or sum(v<threshold for v in values)<max(2,int(np.ceil(len(values)*bad_fraction)))
