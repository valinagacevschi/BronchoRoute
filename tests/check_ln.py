import nibabel as nib
import numpy as np
from app.mediastinal import infer
from pathlib import Path
import sys
a=np.eye(4);a[:3,3]=[-40,-48,-40]
x,y,z=np.indices((80,96,80))
l=((x-40)**2+(y-48)**2+(z-40)**2)<31**2
ct=nib.Nifti1Image(np.where(l,-700,50).astype('int16'),a)
lobes=nib.Nifti1Image(l.astype('uint8'),a)
meta=dict(shape=list(ct.shape),affine=a.tolist())
def fake(data,path):
    p=np.zeros_like(data);p[55:73,55:73,62:82]=.9;return p
out=infer(ct,lobes,meta,None,fake)
assert len(out['components'])==1
coord=np.unravel_index(out['components'][0]['indices'],ct.shape,order='F')
assert np.allclose(np.mean(coord,axis=1),[40,48,40])
try:infer(ct,nib.Nifti1Image(l.astype('uint8'),np.eye(4)),meta,None,fake)
except ValueError:pass
else:raise AssertionError('accepted wrong grid')
if len(sys.argv)>1:
    print('Synthetic model run, components:',len(infer(ct,lobes,meta,Path(sys.argv[1]))['components']))
print('Spatial tests passed')
