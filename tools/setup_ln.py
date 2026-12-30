"""Explicit one-time model download for research. Never reads case data."""
from pathlib import Path
import hashlib, tempfile, zipfile, os
import gdown
from convert_agu import convert
url='https://drive.google.com/uc?id=1DBIl8JyXEo6YdM9uNyo3vrv5T2WsYSXT'
if __name__=='__main__':
    out=Path.home()/'.bronchoroute'/'agu.onnx'
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():
        raise SystemExit('A local model already exists. Existing file left unchanged.')
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        base=Path(folder)
        archive=base/'models.zip'
        if not gdown.download(url,str(archive),quiet=False,use_cookies=False):
            raise SystemExit('Could not download models. See README for local conversion.')
        with archive.open('rb') as stream:
            if hashlib.file_digest(stream,'md5').hexdigest()!='434775bebd64910e01f4198eab251666':
                raise SystemExit('Archive differs from the published checksum.')
        with zipfile.ZipFile(archive) as z:
            hd5=base/'model.hd5'
            hd5.write_bytes(z.read('AGUNet/model.hd5'))
        convert(hd5,base/'agu.onnx')
        os.link(base/'agu.onnx',out)
    print('Local model installed at',out)
