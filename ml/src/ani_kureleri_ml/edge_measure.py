"""Isolated desktop ONNX CPU performance measurement."""
import argparse
import ctypes
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import onnxruntime as ort


def cpu_session(path):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def peak_rss():
    if os.name != "nt":
        import resource
        import sys
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss if sys.platform == "darwin" else rss * 1024

    class Counters(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32),
                    ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

    counters = Counters()
    counters.size = ctypes.sizeof(counters)
    proc = ctypes.windll.kernel32.GetCurrentProcess
    proc.restype = ctypes.c_void_p
    info = ctypes.windll.psapi.GetProcessMemoryInfo
    info.argtypes = (ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_uint32)
    if not info(proc(), ctypes.byref(counters), counters.size):
        raise ctypes.WinError()
    return counters.peak


def measure(path):
    base = peak_rss()
    start = perf_counter()
    session = cpu_session(path)
    load_ms = (perf_counter() - start) * 1000
    input_, = session.get_inputs()
    shape = [axis if isinstance(axis, int) else 640 for axis in input_.shape]
    data = np.random.default_rng(42).random(shape, dtype=np.float32)
    feed = {input_.name: data}
    for _ in range(3):
        session.run(None, feed)
    times = []
    for _ in range(10):
        start = perf_counter()
        outputs = session.run(None, feed)
        times.append((perf_counter() - start) * 1000)
    if not all(np.isfinite(value).all() for value in outputs):
        raise ValueError("Nonfinite desktop smoke output")
    return {"input_shape": shape, "outputs": [list(value.shape) for value in outputs],
            "session_load_ms": load_ms, "median_inference_ms": median(times),
            "min_inference_ms": min(times), "max_inference_ms": max(times),
            "baseline_peak_rss_bytes": base, "peak_rss_bytes": peak_rss(),
            "runtime": ort.__version__, "trials": len(times), "warmup": 3, "intra_op_threads": 2}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(args.model)))
