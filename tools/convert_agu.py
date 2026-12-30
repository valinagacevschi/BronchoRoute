"""Convert only the original Bouget AGUNet weights. No Keras deserialisation."""
import argparse, hashlib, json, zipfile, tempfile
from pathlib import Path
import h5py
import onnx
from onnx import helper as H, numpy_helper as N, TensorProto as T

DIGEST = '0bd5b861f0a2b779d37eaf3f352de222e7c1b3b0c0795d8cdb53310522d8f304'

def convert(source, output):
    if hashlib.sha256(source.read_bytes()).hexdigest() != DIGEST:
        raise ValueError('Unexpected AGUNet checkpoint')
    ops, params = [], []
    with h5py.File(source, 'r') as model:
        cfg = json.loads(model.attrs['model_config'])['config']
        last = cfg['output_layers'][0][0]
        for layer in cfg['layers']:
            name, kind, c = layer['name'], layer['class_name'], layer['config']
            if kind == 'InputLayer':
                continue
            inputs = [e[0] for e in layer['inbound_nodes'][0]]
            group = model['model_weights'][name]
            for j, path in enumerate(group.attrs['weight_names']):
                a = group[path][()]
                if a.ndim == 5:
                    a = a.transpose(4, 3, 0, 1, 2)
                inputs.append(f'{name}_w{j}')
                params.append(N.from_array(a, inputs[-1]))
            if kind in ('Conv3D', 'Conv3DTranspose'):
                out = name if c['activation'] == 'linear' else name + '_logit'
                # TF SAME transpose with 3x3x3 kernel and stride 2 crops the high side.
                pad = [0,0,0,1,1,1] if kind == 'Conv3DTranspose' else [c['kernel_size'][0]//2]*6
                ops.append(H.make_node('Conv' if kind=='Conv3D' else 'ConvTranspose',
                                       inputs,[out],pads=pad,strides=c['strides']))
                if out != name:
                    ops.append(H.make_node('Softmax',[out],[name],axis=1) if c['activation']=='softmax'
                               else H.make_node('Relu',[out],[name]))
            else:
                op, attrs = {
                    'BatchNormalizationV1': ('BatchNormalization',dict(epsilon=c.get('epsilon'))),
                    'Activation': ('Sigmoid' if c.get('activation')=='sigmoid' else 'Relu',{}),
                    'Multiply': ('Mul',{}), 'SpatialDropout3D': ('Identity',{}),
                    'Concatenate': ('Concat',dict(axis=1)),
                    'MaxPooling3D': ('MaxPool',dict(kernel_shape=[2]*3,strides=[2]*3)),
                    'AveragePooling3D': ('AveragePool',dict(kernel_shape=[2]*3,strides=[2]*3))
                }[kind]
                ops.append(H.make_node(op,inputs,[name],**attrs))
            if name == last:
                break
    def tensor(name, channels):
        return H.make_tensor_value_info(name,T.FLOAT,[1,channels,128,128,144])
    graph = H.make_graph(ops,'AGUNet',[tensor('input_1',1)],[tensor(last,2)],params)
    out = H.make_model(graph,opset_imports=[H.make_opsetid('',17)],ir_version=9)
    onnx.checker.check_model(out,full_check=True)
    onnx.save(out,output)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(args.archive) as z:
        source = Path(td)/'model.hd5'
        source.write_bytes(z.read('AGUNet/model.hd5'))
        convert(source,args.output)
