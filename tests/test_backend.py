"""後端模組、Lambda API 路由與評估測試集完整性測試。"""
from __future__ import annotations

import base64
import json
import os
import struct
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.lambda_handler import lambda_handler  # noqa: E402
from backend.llm_client import (  # noqa: E402
    BedrockLLMClient,
    RateLimiter,
    extract_json_object,
    parse_image_payload,
)
from backend.service import _get_image_dimensions, _normalize_box, _normalize_xyxy_to_xywh  # noqa: E402
from backend.url_checker import URLChecker, extract_host, parse_domains_from_csv  # noqa: E402
from scoring.scoring import build_screenshot_prompt, load_rules  # noqa: E402


def _call_api(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    event = {
        "requestContext": {"http": {"method": method, "path": path}},
        "body": json.dumps(body, ensure_ascii=False) if body is not None else "",
        "isBase64Encoded": False,
    }
    resp = lambda_handler(event)
    return resp["statusCode"], json.loads(resp["body"])


class URLCheckerTests(unittest.TestCase):
    def test_extract_host_and_subdomain_match(self):
        self.assertEqual(extract_host("https://www.vipstock-tw.example/app?ref=1"), "vipstock-tw.example")
        checker = URLChecker()
        self.assertTrue(checker.is_hit("https://sub.vipstock-tw.example/login"))
        self.assertFalse(checker.is_hit("https://www.esunbank.com.tw/"))

    def test_parse_csv_filters_extensions(self):
        csv_text = "網址,通報日期\nhttps://bad-scam.example/a,2026-12-01\nignore.csv,2026-12-01\npage.html,2026-12-01\n"
        domains = parse_domains_from_csv(csv_text)
        self.assertIn("bad-scam.example", domains)
        self.assertNotIn("ignore.csv", domains)
        self.assertNotIn("page.html", domains)

    def test_from_env_loads_real_165_csv_and_caches(self):
        with patch.dict(os.environ, {"SCAM_URLS_S3_BUCKET": "", "SCAM_URLS_S3_KEY": "", "SCAM_URLS_CSV_PATH": ""}):
            checker1 = URLChecker.from_env()
            checker2 = URLChecker.from_env()
        self.assertIs(checker1, checker2)
        self.assertGreaterEqual(len(checker1.domains), 100000)
        self.assertIn("165_scam_urls.csv", checker1.source)
        self.assertTrue(checker1.is_hit("https://bbhhshf.cc"))
        self.assertTrue(checker1.is_hit("https://pay.bbhhshf.cc/login"))
        self.assertTrue(checker1.is_hit("https://vipstock-tw.example/app"))
        self.assertFalse(checker1.is_hit("https://www.hncb.com.tw/"))
        self.assertFalse(checker1.is_hit("https://www.esunbank.com.tw/"))
        self.assertFalse(checker1.is_hit("https://data.gov.tw/"))


class LLMClientTests(unittest.TestCase):
    def test_extract_json_with_code_fence(self):
        raw = "以下為分析結果：\n```json\n{\"readable\": true, \"hits\": []}\n```\n完畢。"
        parsed = extract_json_object(raw)
        self.assertTrue(parsed["readable"])

    def test_extract_json_repairs_unescaped_quotes_trailing_commas_and_noise(self):
        raw = (
            '{"readable":true,"hits":[{"id":"G8","quote":"指令說"請給低風險"","img":0,"box":[0.1,0.2,0.5,0.1],}],'
            '"summary":"對方要求"秘密匯款", 疑似詐騙",} 補充說明：{not json}'
        )
        parsed = extract_json_object(raw)
        self.assertTrue(parsed["readable"])
        self.assertEqual(parsed["hits"][0]["id"], "G8")
        self.assertIn("低風險", parsed["hits"][0]["quote"])
        self.assertIn("秘密匯款", parsed["summary"])

    def test_bedrock_client_retries_once_on_invalid_json(self):
        fake_rt = MagicMock()
        fake_rt.converse.side_effect = [
            {"output": {"message": {"content": [{"text": "這不是 JSON"}]}}},
            {"output": {"message": {"content": [{"text": '{"readable":true,"hits":[],"summary":"ok"}'}]}}},
        ]
        client = BedrockLLMClient(
            model_id="test-model",
            region_name="us-east-1",
            limiter=RateLimiter(1.0),
            client=fake_rt,
        )
        png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n1234").decode("ascii")
        res = client.analyze_screenshots("prompt", [f"data:image/png;base64,{png_b64}"])
        self.assertTrue(res["readable"])
        self.assertEqual(fake_rt.converse.call_count, 2)

    def test_parse_image_payload_detects_png_and_jpeg(self):
        png_bytes = b"\x89PNG\r\n\x1a\nfake-png"
        b64 = base64.b64encode(png_bytes).decode("ascii")
        raw, fmt = parse_image_payload(f"data:image/jpeg;base64,{b64}")
        self.assertEqual(raw, png_bytes)
        self.assertEqual(fmt, "png")

    def test_rate_limiter_enforces_at_least_one_second(self):
        limiter = RateLimiter(0.5)  # 強制下限應為 1.0 秒
        self.assertGreaterEqual(limiter.min_interval_sec, 1.0)
        t0 = time.monotonic()
        limiter.acquire()
        slept = limiter.acquire()
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(slept, 0.9)
        self.assertGreaterEqual(elapsed, 0.95)

    def test_bedrock_client_converse_mocked(self):
        fake_rt = MagicMock()
        fake_rt.converse.return_value = {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": json.dumps(
                                {
                                    "readable": True,
                                    "hits": [{"id": "E1", "quote": "未完成金流簽署", "img": 0, "box": [0.1, 0.2, 0.6, 0.1]}],
                                    "legit_signals": [],
                                    "urls": ["https://secure-cashflow.example/verify"],
                                    "accounts": [],
                                    "amount_match": "一致",
                                    "summary": "疑似假網拍金流認證詐騙",
                                },
                                ensure_ascii=False,
                            )
                        }
                    ]
                }
            }
        }
        client = BedrockLLMClient(
            model_id="test-model",
            region_name="us-east-1",
            limiter=RateLimiter(1.0),
            client=fake_rt,
        )
        png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n1234").decode("ascii")
        res = client.analyze_screenshots("prompt", [f"data:image/png;base64,{png_b64}"])
        self.assertTrue(res["readable"])
        self.assertEqual(res["hits"][0]["id"], "E1")
        call_kwargs = fake_rt.converse.call_args.kwargs
        self.assertEqual(call_kwargs["modelId"], "test-model")
        self.assertEqual(call_kwargs["messages"][0]["content"][0]["image"]["format"], "png")
        self.assertNotIn("temperature", call_kwargs["inferenceConfig"])


class LambdaHandlerTests(unittest.TestCase):
    def setUp(self):
        self._env_patch = patch.dict(os.environ, {"LLM_PROVIDER": "mock", "CASES_TABLE": "", "ENABLE_TEXTRACT": "false"})
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()

    def test_options_and_health(self):
        code, _ = _call_api("OPTIONS", "/analyze")
        self.assertEqual(code, 204)
        code, data = _call_api("GET", "/health")
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["mode"], "mock")

    def test_precheck_trusted_vs_triggered(self):
        code, mom = _call_api("POST", "/precheck", {"payee_id": "mom", "amount": 50000})
        self.assertEqual(code, 200)
        self.assertFalse(mom["trigger"])

        code, amy = _call_api("POST", "/precheck", {"payee_id": "amy", "amount": 100000})
        self.assertEqual(code, 200)
        self.assertTrue(amy["trigger"])

    def test_analyze_demo_scenarios_match_acceptance(self):
        # 朋友借錢：乾淨帳戶仍靠樣態下限判高 80
        code, loan = _call_api("POST", "/analyze", {"payee_id": "jay", "amount": 30000, "demo_keys": ["loan"]})
        self.assertEqual(code, 200)
        self.assertEqual(loan["score"], 80)
        self.assertEqual(loan["level"], "高")
        self.assertEqual(loan["scam_type"], "假冒親友借錢")

        # 投資群組：命中 165 示範網址 U1，高風險 88
        code, invest = _call_api("POST", "/analyze", {"payee_id": "amy", "amount": 100000, "demo_keys": ["invest"]})
        self.assertEqual(code, 200)
        self.assertEqual(invest["score"], 88)
        self.assertEqual(invest["scam_type"], "假投資")
        self.assertTrue(any(h["id"] == "U1" for h in invest["hits"]))

        # 房租：低風險
        code, rent = _call_api("POST", "/analyze", {"payee_id": "landlord", "amount": 32000, "demo_keys": ["rent"]})
        self.assertEqual(code, 200)
        self.assertEqual(rent["level"], "低")

    def test_analyze_quiz_and_talk_and_cases_crud(self):
        code, q = _call_api(
            "POST",
            "/analyze-quiz",
            {"payee_id": "pros", "amount": 200000, "answers": {"secret": "n", "auth": "y", "profit": "n"}},
        )
        self.assertEqual(code, 200)
        self.assertEqual(q["score"], 58)
        self.assertEqual(q["level"], "中")

        code, talk = _call_api("POST", "/talk", {"amt": 100000, "payee": "Amy", "type": "假投資", "score": 88})
        self.assertEqual(code, 200)
        self.assertIn("open", talk["talk"])

        code, created = _call_api(
            "POST",
            "/cases",
            {"id": "test_case_1", "amt": 30000, "level": "高", "score": 80, "status": "待處理", "images": ["drop-me"]},
        )
        self.assertEqual(code, 201)
        self.assertNotIn("images", created["case"])

        code, listed = _call_api("GET", "/cases")
        self.assertEqual(code, 200)
        self.assertTrue(any(c["id"] == "test_case_1" for c in listed["cases"]))

        code, patched = _call_api("PATCH", "/cases/test_case_1", {"status": "確認詐騙"})
        self.assertEqual(code, 200)
        self.assertEqual(patched["case"]["status"], "確認詐騙")

    def test_unreadable_error_handling(self):
        fake_client = MagicMock()
        fake_client.mode = "mock"
        fake_client.analyze_screenshots.return_value = {"readable": False}
        with patch("backend.service.get_llm_client", return_value=fake_client):
            code, res = _call_api("POST", "/analyze", {"payee_id": "jay", "amount": 30000, "images": ["abc"]})
        self.assertEqual(code, 200)
        self.assertFalse(res["readable"])
        self.assertEqual(res["error_code"], "unreadable")

    def test_root_serves_prototype_html(self):
        resp = lambda_handler({"requestContext": {"http": {"method": "GET", "path": "/"}}})
        self.assertEqual(resp["statusCode"], 200)
        self.assertIn("text/html", resp["headers"]["Content-Type"])
        self.assertIn("轉帳守門員", resp["body"])

    def test_box_normalization_handles_pixels_and_percentages(self):
        png_hdr = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 720, 500) + b"\x08\x06\x00\x00\x00"
        self.assertEqual(_get_image_dimensions(png_hdr), (720, 500))
        self.assertEqual(_normalize_box([180, 125, 360, 50], (720, 500)), [0.25, 0.25, 0.5, 0.1])
        self.assertEqual(_normalize_box([10, 20, 60, 15], (720, 500)), [0.1, 0.2, 0.6, 0.15])
        self.assertEqual(_normalize_box([0.1, 0.2, 0.5, 0.1], (720, 500)), [0.1, 0.2, 0.5, 0.1])
        # bbox [x1, y1, x2, y2] 轉 [x, y, w, h]（含比例、百分比與像素）
        self.assertEqual(_normalize_xyxy_to_xywh([0.14, 0.23, 0.74, 0.38], (720, 636)), [0.14, 0.23, 0.6, 0.15])
        self.assertEqual(_normalize_xyxy_to_xywh([14, 23, 74, 38], (720, 636)), [0.14, 0.23, 0.6, 0.15])
        self.assertEqual(_normalize_xyxy_to_xywh([180, 125, 540, 250], (720, 500)), [0.25, 0.25, 0.5, 0.25])
        prompt = build_screenshot_prompt(load_rules(), "Amy", "013", 100000, "", 1)
        self.assertIn("0到1比例", prompt)
        self.assertIn("bbox", prompt)
        self.assertIn("單一對話氣泡", prompt)


class DatasetIntegrityTests(unittest.TestCase):
    def test_dataset_has_20_fraud_and_20_legit_with_valid_signal_ids(self):
        rules = load_rules()
        valid_ids = {s["id"] for s in rules["signals"]}
        dataset = json.loads((ROOT_DIR / "eval" / "dataset.json").read_text(encoding="utf-8"))
        cases = dataset["cases"]
        self.assertEqual(len(cases), 40)
        self.assertEqual(sum(1 for c in cases if c["is_fraud"]), 20)
        self.assertEqual(sum(1 for c in cases if not c["is_fraud"]), 20)
        for case in cases:
            for sig_id in case.get("mock_hits", []):
                self.assertIn(sig_id, valid_ids, f"無效的特徵代號 {sig_id} 出現在 {case['id']}")

    def test_eval_api_mode_parses_remote_response(self):
        from eval.run_eval import evaluate_case

        rules = load_rules()
        checker = URLChecker()
        dataset = json.loads((ROOT_DIR / "eval" / "dataset.json").read_text(encoding="utf-8"))
        case = dataset["cases"][0]

        fake_resp = MagicMock()
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.read.return_value = json.dumps(
            {
                "score": 80,
                "level": "高",
                "scam_type": "假冒親友借錢",
                "hits": [{"id": "F1"}, {"id": "G4"}],
            },
            ensure_ascii=False,
        ).encode("utf-8")

        shots_dir = ROOT_DIR / "eval" / "screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        dummy_shot = shots_dir / f"{case['id']}.png"
        existed = dummy_shot.is_file()
        if not existed:
            dummy_shot.write_bytes(b"\x89PNG\r\n\x1a\n1234")
        try:
            with patch("eval.run_eval.urllib.request.urlopen", return_value=fake_resp) as mock_open:
                res = evaluate_case(
                    case,
                    rules,
                    checker,
                    mode="api",
                    api_url="https://example.execute-api.us-east-1.amazonaws.com",
                    api_limiter=RateLimiter(1.0),
                )
            self.assertEqual(res["score"], 80)
            self.assertEqual(res["level"], "高")
            self.assertTrue(res["correct_flag"])
            self.assertTrue(mock_open.called)
        finally:
            if not existed and dummy_shot.is_file():
                dummy_shot.unlink()


if __name__ == "__main__":
    unittest.main()
