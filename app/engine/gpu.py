"""Konfiguracja CUDA: biblioteki NVIDIA z pakietów pip, dostawcy ONNX Runtime, monitoring GPU."""
from __future__ import annotations

import logging
import os
import site
import sys
from functools import lru_cache
from pathlib import Path

from ..config import settings

log = logging.getLogger("anon.gpu")
_dll_handles: list = []


def _nvidia_dirs() -> list[Path]:
    roots = [Path(p) for p in site.getsitepackages()] + [Path(sys.prefix) / "Lib" / "site-packages"]
    dirs: list[Path] = []
    for root in roots:
        nv = root / "nvidia"
        if nv.is_dir():
            for sub in nv.iterdir():
                for name in ("bin", "lib", "bin/x86_64", "lib/x86_64"):
                    d = sub / name
                    if d.is_dir() and d not in dirs:
                        dirs.append(d)
    return dirs


@lru_cache(maxsize=1)
def setup_cuda_dlls() -> None:
    """Udostępnia cuDNN/cuBLAS z pakietów nvidia-* dla ONNX Runtime i CTranslate2."""
    dirs = _nvidia_dirs()
    if os.name == "nt":
        for d in dirs:
            try:
                _dll_handles.append(os.add_dll_directory(str(d)))
            except OSError:
                pass
    os.environ["PATH"] = os.pathsep.join([str(d) for d in dirs] + [os.environ.get("PATH", "")])
    try:
        import onnxruntime as ort
        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls(directory="")
    except Exception as e:  # pragma: no cover - zależne od środowiska
        log.debug("preload_dlls: %s", e)


@lru_cache(maxsize=1)
def ort_providers() -> list:
    setup_cuda_dlls()
    import onnxruntime as ort
    avail = ort.get_available_providers()
    if settings.use_gpu and "CUDAExecutionProvider" in avail:
        return [("CUDAExecutionProvider", {"device_id": 0, "cudnn_conv_algo_search": "HEURISTIC"}),
                "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


def ort_session(model_path: Path):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.log_severity_level = 3
    sess = ort.InferenceSession(str(model_path), sess_options=opts, providers=ort_providers())
    log.info("ONNX %s -> %s", model_path.name, sess.get_providers()[0])
    return sess


@lru_cache(maxsize=1)
def cuda_available_for_ct2() -> bool:
    if not settings.use_gpu:
        return False
    setup_cuda_dlls()
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def gpu_status() -> dict:
    try:
        import pynvml
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        util = pynvml.nvmlDeviceGetUtilizationRates(h)
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        name = pynvml.nvmlDeviceGetName(h)
        return {"name": name if isinstance(name, str) else name.decode(), "util": util.gpu,
                "mem_used_mb": mem.used // 2 ** 20, "mem_total_mb": mem.total // 2 ** 20}
    except Exception:
        return {"name": None, "util": None, "mem_used_mb": None, "mem_total_mb": None}


# Po resecie sterownika (np. Windows TDR) kontekst CUDA procesu jest trwale uszkodzony –
# każde kolejne wywołanie kończy się tym samym błędem, pomaga tylko nowy proces.
_FATAL = ("cuda failure 999", "unknown error", "cudaerrorlaunchfailure", "an illegal memory access",
          "cudaerrordevicesunavailable", "device-side assert", "cuda_error_launch_failed",
          "cuda driver version is insufficient", "cudnn_status_execution_failed")
RESTART_EXIT_CODE = 75


def is_fatal_gpu_error(e: BaseException) -> bool:
    msg = str(e).lower()
    return ("cuda" in msg or "cudnn" in msg or "cublas" in msg) and any(k in msg for k in _FATAL)


def describe() -> dict:
    info = {"onnxruntime": ort_providers()[0] if isinstance(ort_providers()[0], str) else ort_providers()[0][0],
            "ctranslate2_cuda": cuda_available_for_ct2()}
    info.update(gpu_status())
    return info
