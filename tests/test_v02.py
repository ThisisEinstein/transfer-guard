"""v0.2 測試：165 案例補上的特徵與樣態、引用驗證、Bedrock tool use 與自動降級、真實案例檢索。"""
from __future__ import annotations

import base64
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.case_library import find_similar, load_cases  # noqa: E402
from backend.llm_client import BedrockLLMClient, RateLimiter  # noqa: E402
from scoring.scoring import (  # noqa: E402
    Payee,
    build_system_prompt,
    build_tool_spec,
    evaluate_signals,
    final_score,
    load_rules,
    precheck,
    quote_in_transcript,
    verify_hits,
)

R = load_rules()
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n1234").decode("ascii")
CLEAN = Payee("新收款人", account_age_days=900, sources_24h=2)


class NewSignalTests(unittest.TestCase):
    def _level(self, hits):
        pre = precheck(R, CLEAN, 20000, 6500, hour=12)
        return final_score(R, pre, evaluate_signals(R, hits))

    def test_otp_or_password_request_is_high(self):
        self.assertEqual(self._level(["G10"]).level, "高")

    def test_video_guided_banking_is_high(self):
        self.assertEqual(self._level(["G11"]).level, "高")

    def test_id_photo_request_alone_is_mid(self):
        self.assertEqual(self._level(["G12"]).level, "中")

    def test_fake_loan_pattern(self):
        f = self._level(["D1", "G7"])
        self.assertEqual(f.level, "高")
        self.assertEqual(f.scam_type, "假貸款")
        self.assertEqual(self._level(["D1"]).level, "中")

    def test_borrow_to_invest_counts_toward_investment(self):
        f = self._level(["I2", "I5"])
        self.assertEqual(f.level, "高")
        self.assertEqual(f.scam_type, "假投資")

    def test_every_signal_has_definition(self):
        for s in R["signals"]:
            self.assertTrue(s.get("definition"), s["id"])

    def test_c1_counter_example_mentions_renewal(self):
        c1 = next(s for s in R["signals"] if s["id"] == "C1")
        self.assertIn("續約", c1["counter_example"])


class PromptAndToolTests(unittest.TestCase):
    def test_system_prompt_has_security_rules_and_definitions(self):
        sp = build_system_prompt(R)
        self.assertIn("G8", sp)
        self.assertIn("不可信", sp)
        self.assertIn("不算：", sp)
        self.assertIn("轉錄", sp)

    def test_tool_spec_enum_excludes_tool_only_signal(self):
        spec = build_tool_spec(R)
        enum = spec["toolSpec"]["inputSchema"]["json"]["properties"]["hits"]["items"]["properties"]["id"]["enum"]
        self.assertIn("G10", enum)
        self.assertNotIn("U1", enum)


class QuoteVerificationTests(unittest.TestCase):
    def test_fuzzy_quote_match(self):
        lines = ["林老師帶單的標的，明天開盤必漲停，保證獲利 30%"]
        self.assertTrue(quote_in_transcript("保證獲利30％", lines))
        self.assertFalse(quote_in_transcript("不要告訴銀行", lines))

    def test_verify_drops_hallucinated_text_but_keeps_visual(self):
        hits = [
            {"id": "I1", "quote": "保證獲利 30%", "evidence": "文字"},
            {"id": "G1", "quote": "不要告訴銀行", "evidence": "文字"},
            {"id": "G4", "quote": "無回應", "evidence": "畫面元素"},
        ]
        kept, dropped = verify_hits(hits, [{"speaker": "對方", "text": "保證獲利 30%，名額有限"}])
        self.assertEqual([h["id"] for h in kept], ["I1", "G4"])
        self.assertEqual([h["id"] for h in dropped], ["G1"])

    def test_no_transcript_keeps_everything(self):
        hits = [{"id": "I1", "quote": "x"}]
        self.assertEqual(verify_hits(hits, None), (hits, []))


def _tool_response(payload):
    return {"output": {"message": {"content": [{"toolUse": {"toolUseId": "t1", "name": "report_fraud_evidence", "input": payload}}]}}}


class BedrockToolUseTests(unittest.TestCase):
    def _client(self, fake):
        with patch.dict(os.environ, {"BEDROCK_USE_TOOL": "true", "BEDROCK_PROMPT_CACHE": "true"}):
            return BedrockLLMClient(model_id="m", region_name="us-east-1", limiter=RateLimiter(1.0), client=fake)

    def test_tool_use_path_with_system_and_cache(self):
        fake = MagicMock()
        fake.converse.return_value = _tool_response({
            "readable": True,
            "transcript": [{"img": 0, "speaker": "對方", "text": "在忙嗎，有件事想拜託你"}],
            "hits": [{"id": "F2", "quote": "在忙嗎", "evidence": "文字", "img": 0}],
            "summary": "疑似假冒親友",
        })
        c = self._client(fake)
        res = c.analyze_screenshots("交易資訊", [PNG], system="SYS", tool=build_tool_spec(R))
        self.assertEqual(res["hits"][0]["id"], "F2")
        self.assertEqual(res["transcript"][0]["speaker"], "對方")
        kw = fake.converse.call_args.kwargs
        self.assertEqual(kw["system"][0]["text"], "SYS")
        self.assertIn("cachePoint", kw["system"][1])
        self.assertEqual(kw["toolConfig"]["toolChoice"]["tool"]["name"], "report_fraud_evidence")
        self.assertNotIn("temperature", kw["inferenceConfig"])
        self.assertEqual(c.last_path, "tool+cache")

    def test_cache_unsupported_retries_without_cache(self):
        err = Exception("cache not supported")
        err.response = {"Error": {"Code": "ValidationException"}}
        fake = MagicMock()
        fake.converse.side_effect = [err, _tool_response({"readable": True, "hits": [], "summary": "ok"})]
        c = self._client(fake)
        res = c.analyze_screenshots("交易資訊", [PNG], system="SYS", tool=build_tool_spec(R))
        self.assertTrue(res["readable"])
        self.assertEqual(fake.converse.call_count, 2)
        self.assertNotIn("cachePoint", json.dumps(fake.converse.call_args.kwargs["system"]))
        self.assertEqual(c.last_path, "tool")

    def test_tool_failure_falls_back_to_text_json(self):
        err = Exception("tool not supported")
        err.response = {"Error": {"Code": "AccessDeniedException"}}
        fake = MagicMock()
        fake.converse.side_effect = [
            err,
            {"output": {"message": {"content": [{"text": '{"readable":true,"hits":[{"id":"I1","quote":"保證獲利"}],"summary":"x"}'}]}}},
        ]
        c = self._client(fake)
        res = c.analyze_screenshots("交易資訊", [PNG], system="SYS", tool=build_tool_spec(R))
        self.assertEqual(res["hits"][0]["id"], "I1")
        self.assertTrue(c.last_path.startswith("text"))
        self.assertNotIn("toolConfig", fake.converse.call_args.kwargs)


class CaseLibraryTests(unittest.TestCase):
    def test_library_loaded_with_valid_signals(self):
        ids = {s["id"] for s in R["signals"]}
        cases = load_cases()
        self.assertGreaterEqual(len(cases), 50)
        for c in cases:
            self.assertTrue(set(c["signals"]) <= ids, c["id"])

    def test_find_similar_prefers_same_pattern(self):
        res = find_similar("假冒親友借錢", ["F1", "F2", "F5", "G4"])
        self.assertEqual(len(res), 2)
        self.assertTrue(all(r["same_pattern"] for r in res))
        self.assertTrue(res[0]["date"] and res[0]["city"])
        self.assertTrue(res[0]["story"] and res[0]["loss"])

    def test_case_fields_not_shifted(self):
        """防止欄位錯位：日期必須是民國格式、縣市以縣／市結尾、樣態必須是規則裡的樣態。"""
        import re
        pats = {p["name"] for p in R["patterns"]}
        for c in load_cases():
            self.assertRegex(c["date"], r"^1\d\d-\d\d-\d\d$", c["id"])
            self.assertTrue(c["city"].endswith(("縣", "市")), c["id"])
            self.assertIn(c["pattern"], pats, c["id"])
            self.assertIn(c["loss_src"], {"165", "示意"}, c["id"])
            self.assertIn("化名", c["victim"], c["id"])
            self.assertTrue(c["story"].startswith(c["city"]), c["id"])

    def test_find_similar_each_pattern_returns_same_pattern(self):
        for pat in ["假投資", "假檢警", "假網拍", "解除分期", "假求職", "假貸款", "色情應召", "假交友"]:
            res = find_similar(pat, [])
            self.assertTrue(res and all(r["same_pattern"] for r in res), pat)


class Dataset165Tests(unittest.TestCase):
    def test_dataset_165_integrity_and_dry_run(self):
        data = json.loads((Path(__file__).resolve().parent.parent / "eval" / "dataset_165.json").read_text(encoding="utf-8"))
        ids = {s["id"] for s in R["signals"]}
        lib = {c["id"] for c in load_cases()}
        fraud = [c for c in data["cases"] if c["is_fraud"]]
        legit = [c for c in data["cases"] if not c["is_fraud"]]
        self.assertGreaterEqual(len(fraud), 50)
        self.assertGreaterEqual(len(legit), 20)
        for c in data["cases"]:
            self.assertTrue(set(c["mock_hits"]) <= ids, c["id"])
            if c["is_fraud"]:
                self.assertIn(c["source_case"], lib, c["id"])
            pre = precheck(R, Payee(**{k: c["payee"][k] for k in ("name", "account", "past_transfers", "relation_days", "account_age_days", "sources_24h")}), c["amount"], 6500, hour=12)
            f = final_score(R, pre, evaluate_signals(R, c["mock_hits"]), len(c["mock_legit"]))
            self.assertEqual(f.level != "低", c["is_fraud"], c["id"])


if __name__ == "__main__":
    unittest.main()


class DatasetMix40Tests(unittest.TestCase):
    def test_mix40_integrity(self):
        root = Path(__file__).resolve().parent.parent
        data = json.loads((root / "eval" / "dataset_mix40.json").read_text(encoding="utf-8"))
        ids = {s["id"] for s in R["signals"]}
        cases = data["cases"]
        self.assertEqual(len(cases), 40)
        self.assertEqual(sum(c["is_fraud"] for c in cases), 22)
        self.assertEqual(len({c["id"] for c in cases}), 40)
        for c in cases:
            self.assertTrue(set(c["mock_hits"]) <= ids, c["id"])
            self.assertTrue((root / "eval" / "screenshots_mix40" / f"{c['id']}.png").is_file(), c["id"])
