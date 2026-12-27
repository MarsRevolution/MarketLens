"""Isolate KiT execution and validate its portable output."""
import json
import math
import os
from pathlib import Path
from statistics import mean, stdev
import subprocess
from tempfile import TemporaryDirectory

from app.providers import live

from . import store
from .anchor import FIELDS

ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / ".cache"
MODEL = "KiT-300M"
MODEL_VERSION = ("78c77f9bb44b7829162644966a2828c95c982d00:"
                 "7637d62c76ab9cce78de04a439f952b25c2a427cd46d4292d4ad9511633ed0b7")
HORIZON = 20
N_PATHS = 16
QUANTILES = {"q05": .05, "q25": .25, "q50": .5, "q75": .75, "q95": .95}


def validate(inputs: dict, result: dict, seed: int) -> list:
    if (result["input_hash"] != inputs["input_hash"] or result["seed"] != seed
            or result["anchor_close"] != inputs["anchor_close"] or result["unit"] != "CNY/shares"
            or result["model"] != MODEL or not result["model_version"]):
        raise ValueError("KiT 输出与锚点、种子、单位或模型版本不匹配")
    paths = result["paths"]
    if len(paths) != N_PATHS or any(len(path) != HORIZON for path in paths):
        raise ValueError("KiT 输出须包含 16 条各 20 步的路径")
    for path in paths:
        for row in path:
            if len(row) != len(FIELDS) or not all(type(x) in (int, float) and math.isfinite(x) for x in row):
                raise ValueError("KiT 路径包含无效值")
            o, h, low, c, v = row
            if not 0 < low <= min(o, c) <= max(o, c) <= h or v < 0:
                raise ValueError("KiT 路径违反 OHLCV 约束")
    return paths


def summarize(paths: list, anchor_close: float) -> dict:
    closes = [[row[3] for row in path] for path in paths]
    log_returns = [[math.log(c / p) for c, p in zip(path, [anchor_close, *path])] for path in closes]
    terminal = [math.log(path[-1] / anchor_close) for path in closes]
    bands = {key: [] for key in QUANTILES}
    for step in zip(*closes):
        prices = sorted(step)
        for key, q in QUANTILES.items():
            index = q * (len(prices) - 1)
            low = int(index)
            bands[key].append(prices[low] + (prices[low + 1] - prices[low]) * (index - low))
    # A single future step has no within-path sample variance. Use dispersion
    # across scenarios instead of an undefined standard deviation.
    sigma = stdev(terminal) if len(closes[0]) == 1 else mean(stdev(path) for path in log_returns)
    return {"mu": mean(terminal), "sigma": sigma,
            "p_kit": sum(r > 0 for r in terminal) / len(terminal),
            "bands": bands, "terminal_returns": {key: values[-1] / anchor_close - 1 for key, values in bands.items()}}


def default_device() -> str:
    """CUDA is the project default; CPU fallback must be explicitly requested."""
    device = os.getenv("KIT_DEVICE", "cuda").strip().lower()
    if device not in ("cuda", "cpu", "auto"):
        raise ValueError("KIT_DEVICE must be cuda, cpu or auto")
    return device


def environment():
    upstream = Path(os.getenv("KIT_HOME", CACHE / "kit-upstream"))
    default_python = CACHE / "kit-env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python = os.getenv("KIT_PYTHON", str(default_python))
    weights = Path(os.getenv("KIT_WEIGHTS", upstream / "ckpt" / "step_market_284M.pt"))
    if not weights.is_file() or not upstream.is_dir() or not Path(python).is_file():
        raise ValueError("KiT 权重或独立推理环境尚未就绪")
    if not all((weights.parent/name).is_file() for name in ("stats.json","instruments.json")):
        raise ValueError("KiT 缺少统计参数或标的字典")
    return upstream,python,weights


def infer(inputs: dict, seed: int) -> dict:
    inputs = {**inputs, "device": inputs.get("device") or default_device()}
    upstream,python,weights = environment()
    CACHE.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=CACHE) as temporary:
        source = Path(temporary) / "input.json"
        destination = Path(temporary) / "output.json"
        source.write_text(store.encode({**inputs, "seed": seed, "symbol": f"{inputs['code']}.{live._exchange(inputs['code'])}"}),
                          encoding="utf-8")
        cmd = [python, str(ROOT / "backend" / "kit_worker.py"), str(upstream), str(weights), str(source), str(destination)]
        process = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=540, check=False)
        if process.returncode:
            raise ValueError("KiT 推理失败：" + (process.stderr.strip().splitlines() or ["未知错误"])[-1][:400])
        result = json.loads(destination.read_text(encoding="utf-8"))
        if inputs["device"] != "auto" and result.get("device") != inputs["device"]:
            raise ValueError("KiT returned a different device than requested")
        return result
