"""Experimental local AGUNet inference. No automatic download or case writes."""
import hashlib
import os
import threading
from pathlib import Path

import numpy as np

_LOCK = threading.Lock()
MODEL_SHAPE = (128,128,144)


def predict(data, path):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.enable_cpu_mem_arena = False
    session = ort.InferenceSession(str(path),opts,providers=['CPUExecutionProvider'])
    y = session.run(None,{'input_1':np.ascontiguousarray(data[None,None],dtype=np.float32)})[0]
    if (y.shape != (1,2,*MODEL_SHAPE) or not np.isfinite(y).all()
            or y.min() < 0 or y.max() > 1 or not np.allclose(y.sum(1),1,atol=1e-5)):
        raise ValueError('Invalid model output')
    return y[0,1].copy()


def infer(ct,lungs,meta,path,run=predict):
    import nibabel as nib
    from nibabel.processing import resample_to_output, resample_from_to
    from scipy import ndimage as ndi
    if (len(ct.shape)!=3 or ct.shape!=lungs.shape or
            not np.allclose(ct.affine,lungs.affine,atol=1e-4,rtol=0)):
        raise ValueError('CT and lobe grids differ')
    if not np.all(np.isfinite(ct.affine)) or abs(np.linalg.det(ct.affine[:3,:3]))<1e-6:
        raise ValueError('Invalid CT geometry')
    # Work in physical RAS, using existing lobe masks as a lung bounding box.
    iso = resample_to_output(ct, (1,1,1), order=1, cval=-1024)
    lobes = resample_from_to(lungs,iso,order=0)
    box = ndi.find_objects(np.asarray(lobes.dataobj)>0,max_label=1)[0]
    if box is None or any(a.stop-a.start<8 for a in box):
        raise ValueError('Missing or incomplete lung mask')
    vol = np.asarray(iso.dataobj)[box].astype(np.float32)
    if not np.isfinite(vol).all():
        raise ValueError('Non-finite CT values')
    # Linear centre-aligned resizing, with antialiasing for downsampling.
    ratio = np.array(vol.shape)/MODEL_SHAPE
    filtered = ndi.gaussian_filter(vol,np.maximum(0,(ratio-1)/2),mode='mirror')
    x = ndi.zoom(filtered,1/ratio,order=1,mode='mirror',grid_mode=True).clip(-250,500)
    del filtered
    if x.max() == x.min():
        raise ValueError('No CT contrast in lung crop')
    prob = run((x-x.min())/np.ptp(x),path)
    p = ndi.zoom(prob,ratio,order=1,mode='mirror',grid_mode=True)
    offset = np.eye(4)
    offset[:3,3] = [a.start for a in box]
    target = (tuple(meta['shape']),np.array(meta['affine']))
    mapped = resample_from_to(nib.Nifti1Image(p,iso.affine@offset),target,order=1)
    field = np.asarray(mapped.dataobj)
    binary = field >= 0.5
    if binary.sum()>500000:
        raise ValueError('Excessive predicted volume. Review CT and model.')
    ids,count = ndi.label(binary)
    if count>500:
        raise ValueError('Too many components to review. Inspect model input.')
    candidates = []
    for i,b in enumerate(ndi.find_objects(ids),1):
        coords = np.argwhere(ids[b]==i)+[a.start for a in b]
        flat = np.ravel_multi_index(coords.T,field.shape,order='F')
        peak = int(np.argmax(field[tuple(coords.T)]))
        candidates.append(dict(indices=flat.tolist(),peak=int(flat[peak])))
    candidates.sort(key=lambda item:len(item['indices']),reverse=True)
    return dict(shape=meta['shape'],affine=meta['affine'],components=candidates,threshold=0.5)


def scan(case_id):
    from app.caseref import CaseRef
    from app.ct_crop import build_ct_crop
    import nibabel as nib
    path = Path(os.environ.get('BR_LN_MODEL',str(Path.home()/'.bronchoroute'/'agu.onnx')))
    if not path.is_file():
        raise ValueError('Local AGUNet model missing. See the module setup guide.')
    if not _LOCK.acquire(blocking=False):
        raise ValueError('A lymph node scan is already running')
    try:
        ref = CaseRef.parse(case_id)
        def signature():
            return [(p.stat().st_size,p.stat().st_mtime_ns) for p in (ref.ct,ref.lobes,path)]
        start = signature()
        meta = build_ct_crop(case_id)
        result = infer(nib.load(ref.ct),nib.load(ref.lobes),meta,path)
        result['model_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        if signature()!=start:
            raise ValueError('Input changed during processing. Reload the case.')
        return result
    finally:
        _LOCK.release()
