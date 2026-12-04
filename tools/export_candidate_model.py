"""Export the fixed, local YOLOv5s v7 checkpoint into three OpenCV DNN heads.

Run in an export environment with the pinned upstream YOLOv5 v7 source, PyTorch
and ONNX available. The Edge itself uses only its existing OpenCV and NumPy.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from types import MethodType


CHECKPOINT_SHA256 = '8b3b748c1e592ddd8868022e8732fde20025197328490623cc16c6f24d0782ee'

def retain_scale_upsampling(path):
    """YOLOv5's two nearest upsamplers double H/W for every input shape."""
    import onnx
    from onnx import TensorProto, helper
    model = onnx.load(path)
    graph = model.graph
    resizes = [node for node in graph.node if node.op_type == 'Resize']
    if len(resizes) != 2:
        raise ValueError('Expected the two YOLOv5 v7 spatial upsamplers')
    graph.initializer.extend([
        helper.make_tensor('upsample_roi', TensorProto.FLOAT, [0], []),
        helper.make_tensor('upsample_scale', TensorProto.FLOAT, [4], [1., 1., 2., 2.]),
    ])
    for node in resizes:
        image = node.input[0]
        del node.input[:]
        node.input.extend([image, 'upsample_roi', 'upsample_scale'])
    needed = {item.name for item in graph.output}
    active = []
    for node in reversed(graph.node):
        if needed.intersection(node.output):
            active.append(node)
            needed.update(node.input)
    del graph.node[:]
    graph.node.extend(reversed(active))
    onnx.checker.check_model(model)
    onnx.save(model, path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('yolov5_dir',type=Path)
    parser.add_argument('weights',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    if hashlib.sha256(args.weights.read_bytes()).hexdigest()!=CHECKPOINT_SHA256:
        raise ValueError('Expected the known YOLOv5s v7 checkpoint')
    sys.path.insert(0,str(args.yolov5_dir.resolve()))
    os.environ['YOLOv5_AUTOINSTALL']='false'
    # This specific, integrity-checked checkpoint contains the original YOLO model class.
    os.environ['TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD']='1'
    import torch
    from models.experimental import attempt_load
    torch.set_num_threads(2)
    net=attempt_load(str(args.weights),device=torch.device('cpu'),inplace=False,fuse=True).eval()
    head=net.model[-1]
    strides=[int(v) for v in head.stride]
    names=[net.names[i] for i in range(80)]
    anchors=(head.anchors*head.stride.view(-1,1,1)).tolist()
    def output_logits(layer, tensors):
        return tuple(conv(layer_input) for conv,layer_input in zip(layer.m,tensors))
    head.forward=MethodType(output_logits,head)
    outputs=['head_'+str(s) for s in strides]
    args.output.mkdir(parents=True,exist_ok=True)
    path=args.output/'yolov5s-heads.onnx'
    torch.onnx.export(net,torch.zeros((1,3,480,640)),str(path),opset_version=12,
                      input_names=['images'],output_names=outputs,dynamo=False)
    retain_scale_upsampling(path)
    metadata={'checkpoint_sha256':CHECKPOINT_SHA256,'model_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
              'labels':names,'anchors':anchors,'strides':strides,'outputs':outputs}
    (args.output/'yolov5s-heads.json').write_text(json.dumps(metadata,indent=1)+'\n',encoding='utf8')
    print(metadata['model_sha256'])


if __name__=='__main__':main()
