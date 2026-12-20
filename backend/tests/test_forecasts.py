import json
from contextlib import closing
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.analysis import anchor, experiments, forecast, kit_adapter, news_control, openai_debate, signals, store
from app.analysis.align import boundary, timestamp
from app.providers import intel


def days(count):
    start = date(2025, 10, 1)
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def bar(day, price=100):
    return dict(open=price, high=price + 1, low=price - 1, close=price, volume=1000,
                bar_end=boundary(day).isoformat(), trade_date=day)


class ForecastTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        database = patch.object(intel, "DB_PATH", Path(temp.name) / "forecasts.db")
        database.start()
        self.addCleanup(database.stop)

    def test_cuda_default_and_device_specific_forecast_cache(self):
        from app.routers.forecasts import ForecastRequest
        from app.routers.backtests import Batch
        with patch.dict("os.environ", {"KIT_DEVICE": "cuda"}):
            self.assertEqual(ForecastRequest().device, "cuda")
            self.assertEqual(Batch(dataset_id="test").device, "cuda")
            self.assertEqual(ForecastRequest(device="cpu").device, "cpu")
        with patch.dict("os.environ", {"KIT_DEVICE": "cpu"}):
            self.assertEqual(ForecastRequest().device, "cpu")
        paths = [[[100, 101, 99, 100, 500] for _ in range(20)] for _ in range(16)]
        run = {"paths": paths, "path_hash": store.digest(paths), "seed": 91000,
               "anchor_close": 100, "events": [], "calculation": {"version": signals.VERSION},
               "horizons": {}, "model": {"model_version": kit_adapter.MODEL_VERSION, "device": "cpu"}}
        with closing(store.db()) as conn, conn:
            conn.execute("INSERT INTO forecast_runs VALUES (?, ?, ?, ?)",
                         ("cpu-run", "input", run["path_hash"], store.encode(run)))
        self.assertIsNone(forecast.latest("input", 91000, "cuda"))
        self.assertEqual(forecast.latest("input", 91000, "cpu")["model"]["device"], "cpu")

    def test_cutoff_preserves_input_when_later_bars_and_text_versions_are_added(self):
        sessions = days(252)
        end = timestamp(sessions[250] + "T11:30:00+08:00")
        seen = store.utc(end - timedelta(minutes=1))
        with closing(store.db()) as db, db:
            db.executemany("INSERT INTO forecast_bars VALUES (?, ?, ?, ?, ?)", [
                ("600519", boundary(day).isoformat(), "sina", seen, store.encode({k: bar(day)[k] for k in anchor.FIELDS}))
                for day in sessions[:250]
            ])
        version = {"intel_id": 1, "version_id": 1, "title": "贵州茅台公告", "source": "cninfo_announcement",
                   "url": "https://example.com/notice", "body_kind": "body", "time_precision": "second",
                   "clean_content": "公司已签订年度采购合同。", "published_at": sessions[250] + "T11:20:00+08:00",
                   "seen_at": seen}
        with patch.object(store, "versions", return_value=[version]):
            first = anchor.build_input("600519", "贵州茅台", end, "frozen", sessions)
        late = {**version, "version_id": 2, "seen_at": store.utc(end + timedelta(seconds=1)),
                "clean_content": "公司已收到行政处罚决定。"}
        with closing(store.db()) as db, db:
            for day in sessions[249:]:
                db.execute("INSERT INTO forecast_bars VALUES (?, ?, ?, ?, ?)", (
                    "600519", boundary(day).isoformat(), "sina", store.utc(end + timedelta(hours=6)),
                    store.encode({k: bar(day, 55)[k] for k in anchor.FIELDS})))
        with patch.object(store, "versions", return_value=[version, late]):
            replay = anchor.build_input("600519", "贵州茅台", end, "frozen", sessions)
        self.assertEqual(first["input_hash"], replay["input_hash"])
        self.assertEqual(first["bar_end"], boundary(sessions[249]).isoformat())
        self.assertEqual([e["version_id"] for e in first["events"]], [1])

    def test_path_validation_and_news_simulation_do_not_change_paths(self):
        paths = [[[100, 101, 99, 100 + .02 * j, 500] for _ in range(20)] for j in range(16)]
        inputs = {"anchor_close": 100, "input_hash": "a"}
        output = {**inputs, "model": kit_adapter.MODEL, "model_version": kit_adapter.MODEL_VERSION,
                  "seed": 42, "unit": "CNY/shares", "paths": paths}
        kit = kit_adapter.summarize(kit_adapter.validate(inputs, output, 42), 100)
        self.assertEqual(kit["p_kit"], 15 / 16)
        for step in zip(*kit["bands"].values()):
            self.assertEqual(tuple(sorted(step)), step)
        event = {"ref": "E1", "effective_weight": .7, "sentiment": -1}
        r = signals.fuse(kit, signals.aggregate([event]), 20)
        result = forecast.simulate({"id": "f", "kit": kit, "path_hash": store.digest(paths),
                                    "horizon": 20, "events": [event], "calculation": r}, [])
        self.assertLess(r["p"], r["p0"])
        self.assertEqual(result["calculation"]["p"], r["p0"])
        self.assertEqual(result["path_hash"], store.digest(paths))
        paths[0][0][1] = 95
        with self.assertRaises(ValueError):
            kit_adapter.validate(inputs, output, 42)

    def test_disagreement_and_ode_zero_strength(self):
        a = {"effective_weight": .4, "half_life_hours": 24, "sentiment": 1, "affects_next_session": True}
        b = {**a, "sentiment": -1}
        aggregate = signals.aggregate([a, b])
        self.assertEqual((aggregate["S"], aggregate["D"]), (0, 1))
        self.assertEqual(news_control.matrix([a], 2, 0), [[0.0] * 5] * 2)
        matrix = news_control.matrix([a], 2, .3)
        self.assertGreater(matrix[0][0], 0)
        self.assertEqual(matrix[1][0], 0)
        self.assertLess(matrix[1][1], matrix[0][1])

    def test_openai_uses_requested_model_and_rejects_unknown_refs(self):
        item = {"claim": "主张", "challenge": "反证", "falsifiable_condition": "待验证", "evidence_ids": ["K1"]}
        roles = {role: item for role in openai_debate.ROLES}
        data = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(roles)}]}]}
        with patch.dict("os.environ", {"OPENAI_BASE_URL": ""}), patch.object(
            openai_debate, "credential", return_value="test-key"
        ), patch.object(
            openai_debate, "_open", return_value=BytesIO(json.dumps(data).encode())
        ) as mocked:
            self.assertEqual(openai_debate._request({}), roles)
        sent = mocked.call_args.args[0]
        self.assertEqual(sent.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(json.loads(sent.data)["model"], "gpt-6.2-sol")
        self.assertEqual(json.loads(sent.data)["reasoning"], {"effort": "low"})
        self.assertFalse(json.loads(sent.data)["store"])
        report = {"id": "forecast", "code": "600519", "anchor_ts": "2026-12-16", "events": [],
                  "kit": {"p_kit": .5, "terminal_returns": {}},
                  "calculation": dict.fromkeys(("S", "I", "D", "p", "p0", "news_pp"), .5)}
        invalid = {**roles, "judge": {**item, "evidence_ids": ["future"]}}
        with patch.object(openai_debate, "credential", return_value="test-key"), patch.object(
            openai_debate, "_request", side_effect=lambda packet, task: invalid.get(task, item)
        ), self.assertRaises(openai_debate.Unavailable):
            openai_debate.build(report)

    def test_openai_gateway_routes_file_credential_only_to_the_configured_gateway(self):
        payload = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "{}"}]}]}
        secret_file = intel.DB_PATH.with_name("api.txt")
        secret_file.write_text("sk-ant-fixture", encoding="utf-8-sig")
        with patch.object(openai_debate, "SECRET_FILE", secret_file), patch.dict(
            "os.environ", {"OPENAI_API_KEY": "", "OPENAI_BASE_URL": "https://gateway.example/v1/"}
        ), patch.object(openai_debate, "_open", return_value=BytesIO(json.dumps(payload).encode())) as opened:
            openai_debate._request({})
            request = opened.call_args.args[0]
            self.assertEqual(request.full_url, "https://gateway.example/v1/responses")
            self.assertEqual(request.get_header("Authorization"), "Bearer sk-ant-fixture")
            self.assertEqual(json.loads(request.data)["model"], "gpt-6.2-sol")
            for base in ("https://api.openai.com./v1", "http://gateway.example/v1",
                         "https://api.openai.com\\@gateway.example/v1"):
                opened.reset_mock()
                with patch.dict("os.environ", {"OPENAI_BASE_URL": base}), self.assertRaises(openai_debate.Unavailable):
                    openai_debate._request({})
                opened.assert_not_called()

    def test_openai_base_url_reads_local_env_and_honors_environment_override(self):
        env_file = intel.DB_PATH.with_name(".env")
        env_file.write_text("OPENAI_BASE_URL=https://gateway.example\n", encoding="utf-8-sig")
        with patch.object(openai_debate, "ENV_FILE", env_file), patch.dict("os.environ", {}, clear=True):
            self.assertEqual(openai_debate.endpoint(), "https://gateway.example/responses")
            with patch.dict("os.environ", {"OPENAI_BASE_URL": ""}):
                self.assertEqual(openai_debate.endpoint(), "https://api.openai.com/v1/responses")

    def test_experiment_purges_overlapping_labels(self):
        sessions = days(175)
        rows = [{"code": "600519", "label": i % 2, "anchor_ts": boundary(day).isoformat(),
                 "target_ts": boundary(sessions[i + 20]).isoformat(), "actual_return": (i % 2 - .5) / 10,
                 "calculation": {"S": None, "D": None, "I": 0, "positive_share": None, "p0": .5, "p": .5},
                 "kit": {"mu": 0, "sigma": .01, "p_kit": .5,
                         "terminal_returns": {"q05": -.1, "q95": .1, "q50": 0}}}
                for i, day in enumerate(sessions[:155])]
        result = experiments.evaluate(rows)
        self.assertTrue(result["folds"])
        for fold in result["folds"]:
            self.assertLess(fold["train_through"][:10], fold["calibration_start"])
            self.assertLess(fold["calibration_through"][:10], fold["test_days"][0])
            self.assertEqual(set(fold["models"]), {"frequency", "news", "kit", "rule", "learned"})
