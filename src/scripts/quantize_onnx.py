import shutil
from onnxruntime.quantization import quantize_dynamic, QuantType

src, dst = "models/bkai_onnx", "models_int8/bkai_onnx"
shutil.copytree(src, dst, ignore=shutil.ignore_patterns("model.onnx"), dirs_exist_ok=True)
quantize_dynamic(f"{src}/model.onnx", f"{dst}/model.onnx", weight_type=QuantType.QInt8)