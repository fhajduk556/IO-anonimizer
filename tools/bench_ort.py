"""Porównanie: zwykłe wywołanie CUDA vs IO binding + CUDA Graph (mniejszy narzut uruchamiania kerneli)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np  # noqa: E402

from app.engine import gpu  # noqa: E402
from app.engine.models import model_path  # noqa: E402

gpu.setup_cuda_dlls()
import onnxruntime as ort  # noqa: E402

N = 30
for name, shape in (("yunet", (1, 3, 640, 640)), ("plate", (1, 3, 640, 640))):
    x = np.random.rand(*shape).astype(np.float32)
    o = ort.SessionOptions()
    o.log_severity_level = 3
    s = ort.InferenceSession(str(model_path(name)), o, providers=gpu.ort_providers())
    inp = s.get_inputs()[0].name
    for _ in range(5):
        s.run(None, {inp: x})
    t = time.perf_counter()
    for _ in range(N):
        s.run(None, {inp: x})
    print(f"{name:6s} zwykle      {(time.perf_counter() - t) / N * 1000:7.1f} ms")

    try:
        o = ort.SessionOptions()
        o.log_severity_level = 3
        s = ort.InferenceSession(str(model_path(name)), o, providers=[
            ("CUDAExecutionProvider", {"enable_cuda_graph": "1", "cudnn_conv_algo_search": "HEURISTIC"})])
        xin = ort.OrtValue.ortvalue_from_numpy(x, "cuda", 0)
        b = s.io_binding()
        b.bind_ortvalue_input(inp, xin)
        outs = []
        for out in s.get_outputs():
            shp = [d if isinstance(d, int) else 1 for d in out.shape]
            ov = ort.OrtValue.ortvalue_from_shape_and_type(shp, np.float32, "cuda", 0)
            b.bind_ortvalue_output(out.name, ov)
            outs.append(ov)
        for _ in range(5):
            s.run_with_iobinding(b)
        t = time.perf_counter()
        for _ in range(N):
            xin.update_inplace(x)
            s.run_with_iobinding(b)
            [ov.numpy() for ov in outs]
        print(f"{name:6s} cuda-graph  {(time.perf_counter() - t) / N * 1000:7.1f} ms")
    except Exception as e:
        print(f"{name:6s} cuda-graph  niedostępny: {str(e)[:200]}")
