"""Prepare and execute an out-of-training-period, fixed-pool historical experiment."""
import argparse
from collections import Counter
import json
from pathlib import Path

from . import history_store, kit_adapter, replay, replay_evaluate


TRAIN_END = "2025-12-31"  # KiT step_market_284M.pt upstream checkpoint documentation
ROOT = Path(__file__).resolve().parents[3]


def prepare(dataset_id, device="cuda", reconstructed_news=False):
    data = history_store.read(dataset_id)
    if data is None:
        raise ValueError("Dataset not found")
    if data["start"] <= TRAIN_END:
        raise ValueError("Formal anchors must be strictly after the checkpoint training cutoff")
    days = [d for d in data["sessions"] if data["start"] <= d <= data["end"]]
    config = {"dataset_id":dataset_id, "stride":1, "limit_per_stock":1000,
              "lookback":14, "device":device, "seed":91000, "use_llm":False,
              "protocol":"post_training_daily_80_35_10_v1"}
    if reconstructed_news:
        config["reconstructed_news"] = True
        config["protocol"] = "publisher_news_reconstruction_sensitivity_v1"
    key = replay.create(config)
    verified = Counter(t["code"] for t in data["texts"] if t["verified_original"] and t["verification"])
    plan = {"batch_id":key, "dataset_id":dataset_id, "codes":data["codes"],
            "start":data["start"], "end":data["end"], "anchor_days":len(days),
            "candidate_samples":replay.status(key)["total"], "checkpoint_training_end":TRAIN_END,
            "model_version":kit_adapter.MODEL_VERSION,
            "verified_text_counts":{c:verified[c] for c in data["codes"]},
            "reconstructed_news_counts":dict(Counter(t["code"] for t in data["texts"] if t.get("reconstructed_available_at"))),
            "evidence_mode":"reconstructed_news_sensitivity_not_point_in_time" if reconstructed_news else "strict_verified_original",
            "protocol":{"train":80,"calibration":35,"test":10,"step":10,
                        "purge":"training/calibration targets strictly precede next partition",
                        "primary_horizon":20,"primary_metric":"Brier score",
                        "comparisons":["frequency","kit","market_calibrated","news","rule","learned","shuffled_news"],
                        "shuffled_news":"matched same-day different-stock subset only"},
            "text_gate":"No news efficacy conclusion without verified event support in train/calibration/test and a matched permutation subset."}
    out = ROOT / "docs" / "validation" / f"formal-plan-{key}.json"
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return key, plan


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset_id")
    parser.add_argument("--device", choices=("cuda","cpu","auto"), default="cuda")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--reconstructed-news", action="store_true", help="Separate sensitivity run; publisher pages may have been edited")
    args = parser.parse_args()
    key, plan = prepare(args.dataset_id, args.device, args.reconstructed_news)
    print(json.dumps(plan,ensure_ascii=False),flush=True)
    if not args.run:
        return
    state = replay.status(key)["status"]
    if state in ("running", "queued"):
        raise SystemExit("Batch already running/queued; do not launch a duplicate")
    if state != "completed":
        replay.set_status(key,"queued")
        replay.run(key)
    state = replay.status(key)
    report = replay_evaluate.report(key)
    result = {"plan":plan,"status":state,"evaluation":report}
    out = ROOT / "docs" / "validation" / f"formal-result-{key}.json"
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"{state['status']}: {state['completed']}/{state['total']}; report: {out}",flush=True)


if __name__ == "__main__":
    main()
