"""Execute official KiT modules in the dedicated model environment."""
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

WEIGHT_SHA = "7637d62c76ab9cce78de04a439f952b25c2a427cd46d4292d4ad9511633ed0b7"
COMMIT = "78c77f9bb44b7829162644966a2828c95c982d00"


def run(home: Path, weights: Path, source: Path, target: Path) -> None:
    import numpy as np
    import pandas as pd
    import torch

    start = time.monotonic()
    checksum = sha256()
    with weights.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 ** 2), b""):
            checksum.update(block)
    if checksum.hexdigest() != WEIGHT_SHA:
        raise ValueError("KiT checkpoint hash mismatch")
    revision = subprocess.check_output(["git", "-C", str(home), "rev-parse", "HEAD"], text=True).strip()
    if revision != COMMIT:
        raise ValueError("KiT source revision mismatch")
    sys.path.insert(0, str(home))
    from kit_v1.config import Config
    from kit_v1.infer import denormalize_paths, flow_sample, paths_to_ohlcv, prepare_inference_window
    from kit_v1.model import KlineDiT

    bulk = source.is_dir()
    data = json.loads((next(source.glob("*.json")) if bulk else source).read_text(encoding="utf-8"))
    directory = weights.parent
    instruments = json.loads((directory / "instruments.json").read_text(encoding="utf-8"))
    stats = json.loads((directory / "stats.json").read_text(encoding="utf-8"))
    requested_device = data.get("device", os.getenv("KIT_DEVICE", "cuda"))
    if requested_device == "cuda" and not torch.cuda.is_available():
        raise ValueError(f"CUDA requested but unavailable (torch={torch.__version__}, CUDA build={torch.version.cuda}). Run backend/setup_kit_cuda.ps1 in a network-enabled PowerShell.")
    device = torch.device(("cuda" if torch.cuda.is_available() else "cpu") if requested_device == "auto" else requested_device)
    if device.type == "cpu":
        torch.set_num_threads(min(8, os.cpu_count() or 1))
    checkpoint = torch.load(weights, map_location="cpu", weights_only=True)
    cfg = Config.from_dict(checkpoint["config"])
    model = KlineDiT(cfg.model)
    ema = checkpoint.get("ema")
    model.load_state_dict({**model.state_dict(), **(ema.get("shadow", ema) if ema else checkpoint["model"])})
    del checkpoint, ema
    model.to(device).eval()
    def predict(data, target):
        start = time.monotonic()
        instrument = instruments.get(data["symbol"], {})
        frame = pd.DataFrame(data["bars"])
        frame["datetime"] = pd.to_datetime(frame["bar_end"]).dt.tz_localize(None)
        days = np.array(frame["trade_date"].to_list(), dtype="datetime64[D]")
        window = prepare_inference_window(frame, "ashare", "1d", Lc=250, Lh=20, stats=stats,
                                          soft_clip_c=cfg.data.soft_clip_c, half_life_days=cfg.data.vol_ema_half_life_days,
                                          sector_id=int(instrument.get("sector", 0)), inst_id=int(instrument.get("vocab_index", 0)),
                                          trading_days=days)
        if window["n_pad"]:
            raise ValueError("KiT context requires 250 real daily bars")
        if device.type == "cuda":
            torch.cuda.reset_peak_memory_stats()
        precision = "fp16" if device.type == "cuda" else "fp32"
        paths = flow_sample(model, window["x_ctx"], window["cond"], Lh=20, steps=32, n_paths=16,
                            generator=torch.Generator().manual_seed(data["seed"]), device=device,
                            chunk_size=4, precision=precision)
        features = denormalize_paths(paths, "ashare", "1d", stats, c=cfg.data.soft_clip_c)[0]
        values = paths_to_ohlcv(features, window["prev_close"], window["prev_ema"], window["half_life_bars"])
        result = {"model": "KiT-300M", "model_version": f"{COMMIT}:{WEIGHT_SHA}", "seed": data["seed"],
                  "input_hash": data["input_hash"], "anchor_close": window["prev_close"], "unit": "CNY/shares",
                  "paths": np.stack([values[key] for key in ("open", "high", "low", "close", "volume")], axis=-1).tolist(),
                  "device": str(device), "precision": precision, "steps": 32, "elapsed_seconds": time.monotonic() - start,
                  "peak_gpu_mib": torch.cuda.max_memory_allocated() / 2**20 if device.type == "cuda" else None,
                  "gpu_name": torch.cuda.get_device_name(device) if device.type == "cuda" else None,
                  "torch_version": torch.__version__, "cuda_version": torch.version.cuda,
                  "calendar": "future_weekday_conditioning"}
        if "control_strength" in data:
            from app.analysis import news_control, signals

            events = [signals.enrich(event, data["anchor_ts"]) for event in data["events"]]
            control = news_control.matrix(events, 20, data["control_strength"])
            correction = torch.tensor(control, dtype=torch.float32, device=device)

            def controlled_velocity(z, t, cond, horizon):
                # Integration runs from time 1 to 0, so subtract the desired feature shift.
                return model(z, t, cond, horizon) - correction

            changed = flow_sample(controlled_velocity, window["x_ctx"], window["cond"], Lh=20, steps=32,
                                  n_paths=16, generator=torch.Generator().manual_seed(data["seed"]),
                                  device=device, chunk_size=4, precision=precision)
            changed_features = denormalize_paths(changed, "ashare", "1d", stats, c=cfg.data.soft_clip_c)[0]
            controlled = paths_to_ohlcv(changed_features, window["prev_close"], window["prev_ema"], window["half_life_bars"])
            controlled_paths = np.stack([controlled[key] for key in ("open", "high", "low", "close", "volume")], axis=-1)
            if not np.isfinite(controlled_paths).all() or not (
                (controlled_paths[..., 2] > 0).all()
                and (controlled_paths[..., 1] >= np.maximum(controlled_paths[..., 0], controlled_paths[..., 3])).all()
                and (controlled_paths[..., 2] <= np.minimum(controlled_paths[..., 0], controlled_paths[..., 3])).all()
                and (controlled_paths[..., 4] >= 0).all()
            ):
                raise ValueError("ODE control produced an invalid OHLCV path")
            metrics = news_control.compare(result["paths"], controlled_paths.tolist(), result["anchor_close"])
            if not correction.any().item() and not math.isclose(metrics["max_abs_difference"], 0, abs_tol=1e-6):
                raise ValueError("zero-strength ODE run changed the baseline paths")
            result["ode_experiment"] = {"strength": data["control_strength"], "matrix": control,
                                        "controlled_paths": controlled_paths.tolist(), **metrics}
        target.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")

    if bulk:
        for item in sorted(source.glob("*.json")):
            predict(json.loads(item.read_text(encoding="utf8")), target/item.name)
            print(item.name,flush=True)
    else:
        predict(data,target)


if __name__ == "__main__":
    run(*(Path(arg) for arg in sys.argv[1:]))
