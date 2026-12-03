"""對 40 筆虛構測試截圖執行防詐評估並產生報告（eval/report.md & eval/results.json）。

用法：
  # 1. 離線驗證評分引擎與報表管線（不需 AWS）
  python eval/run_eval.py --mode dry-run

  # 2. 連線真實 AWS Bedrock 進行 40 張截圖實測（嚴格遵守 <= 1 RPS 規定）
  python eval/run_eval.py --mode bedrock --interval 1.2

  # 3. 直接呼叫已部署的 AWS API Gateway（免裝 boto3、免放本機憑證）
  python eval/run_eval.py --mode api --api-url https://xxxx.execute-api.us-east-1.amazonaws.com --interval 1.2
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.request
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.llm_client import BedrockLLMClient, RateLimiter  # noqa: E402
from backend.local_server import load_dotenv  # noqa: E402
from backend.url_checker import URLChecker  # noqa: E402
from scoring.scoring import (  # noqa: E402
    Payee,
    build_screenshot_prompt,
    build_system_prompt,
    build_tool_spec,
    build_user_prompt,
    evaluate_signals,
    final_score,
    load_rules,
    verify_hits,
)

DATASET_PATH = ROOT_DIR / "eval" / "dataset.json"
SHOTS_DIR = ROOT_DIR / "eval" / "screenshots"
RESULTS_PATH = ROOT_DIR / "eval" / "results.json"
REPORT_PATH = ROOT_DIR / "eval" / "report.md"
REPORT_TITLE = "轉帳守門員模擬測試集評估報告"


def _build_payee(raw: dict[str, Any]) -> Payee:
    return Payee(
        name=raw["name"],
        account=raw.get("account", ""),
        past_transfers=int(raw.get("past_transfers", 0)),
        relation_days=int(raw.get("relation_days", 0)),
        account_age_days=int(raw.get("account_age_days", 3650)),
        sources_24h=int(raw.get("sources_24h", 1)),
        pass_through=bool(raw.get("pass_through", False)),
        on_watchlist=bool(raw.get("on_watchlist", False)),
    )


def _call_remote_analyze(
    api_url: str,
    case: dict[str, Any],
    b64_png: str,
    limiter: RateLimiter,
) -> dict[str, Any]:
    limiter.acquire()
    payload = {
        "payee": case["payee"],
        "amount": int(case["amount"]),
        "memo": case.get("memo", ""),
        "images": [f"data:image/png;base64,{b64_png}"],
        "notify_guardian": False,
    }
    req = urllib.request.Request(
        f"{api_url.rstrip('/')}/analyze",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=35) as resp:
        return json.loads(resp.read().decode("utf-8"))


def evaluate_case(
    case: dict[str, Any],
    rules: dict[str, Any],
    checker: URLChecker,
    mode: str,
    bedrock_client: BedrockLLMClient | None = None,
    api_url: str = "",
    api_limiter: RateLimiter | None = None,
    legacy: bool = False,
) -> dict[str, Any]:
    from scoring.scoring import precheck

    payee = _build_payee(case["payee"])
    amount = int(case["amount"])
    memo = case.get("memo", "")
    pre = precheck(rules, payee, amount, avg_amount=6500, hour=12)

    t0 = time.perf_counter()
    if mode == "api":
        img_path = SHOTS_DIR / f"{case['id']}.png"
        if not img_path.is_file():
            raise FileNotFoundError(f"找不到截圖：{img_path}，請先執行 python eval/generate_shots.py")
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        remote = _call_remote_analyze(api_url, case, b64, api_limiter or RateLimiter(1.2))
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        score = int(remote["score"])
        level = str(remote["level"])
        scam_type = str(remote.get("scam_type", "無明顯詐騙"))
        hit_ids = [h["id"] for h in (remote.get("hits") or []) if h.get("id")]
        matched_urls = [h.get("quote", "") for h in (remote.get("hits") or []) if h.get("id") == "U1"]
    else:
        if mode == "bedrock":
            assert bedrock_client is not None
            img_path = SHOTS_DIR / f"{case['id']}.png"
            if not img_path.is_file():
                raise FileNotFoundError(f"找不到截圖：{img_path}，請先執行 python eval/generate_shots.py")
            b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
            if legacy:
                # v0.1 基準：舊的單一文字 prompt、JSON 文字解析、不做引用驗證
                ai = bedrock_client.analyze_screenshots(
                    build_screenshot_prompt(rules, payee.name, payee.account, amount, memo, 1),
                    [f"data:image/png;base64,{b64}"],
                )
                hit_ids = [h["id"] for h in (ai.get("hits") or [])][:10]
            else:
                ai = bedrock_client.analyze_screenshots(
                    build_user_prompt(payee.name, payee.account, amount, memo, 1),
                    [f"data:image/png;base64,{b64}"],
                    system=build_system_prompt(rules),
                    tool=build_tool_spec(rules),
                )
                kept, _dropped = verify_hits(ai.get("hits") or [], ai.get("transcript"))
                hit_ids = [h["id"] for h in kept][:12]
            urls = ai.get("urls") or []
            legit_cnt = len(ai.get("legit_signals") or [])
        else:
            hit_ids = list(case.get("mock_hits") or [])
            urls = list(case.get("mock_urls") or [])
            legit_cnt = len(case.get("mock_legit") or [])

        matched_urls = checker.check_urls(urls)
        for _ in matched_urls:
            hit_ids.append("U1")

        ev = evaluate_signals(rules, hit_ids)
        fin = final_score(rules, pre, ev, legit_count=legit_cnt)
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        score = fin.score
        level = fin.level
        scam_type = fin.scam_type

    predicted_fraud = level in {"中", "高"}
    return {
        "id": case["id"],
        "source_case": case.get("source_case", ""),
        "category": case["category"],
        "is_fraud": bool(case["is_fraud"]),
        "expected_min_level": case["expected_min_level"],
        "score": score,
        "level": level,
        "scam_type": scam_type,
        "predicted_fraud": predicted_fraud,
        "correct_flag": predicted_fraud == bool(case["is_fraud"]),
        "hit_ids": sorted(set(hit_ids)),
        "matched_urls": matched_urls,
        "latency_ms": latency_ms,
    }


def build_summary(results: list[dict[str, Any]], mode: str, model_id: str) -> dict[str, Any]:
    tp = sum(1 for r in results if r["is_fraud"] and r["predicted_fraud"])
    fn = sum(1 for r in results if r["is_fraud"] and not r["predicted_fraud"])
    fp = sum(1 for r in results if not r["is_fraud"] and r["predicted_fraud"])
    tn = sum(1 for r in results if not r["is_fraud"] and not r["predicted_fraud"])

    total_fraud = tp + fn
    total_legit = tn + fp
    recall = (tp / total_fraud * 100) if total_fraud else 0.0
    precision = (tp / (tp + fp) * 100) if (tp + fp) else 0.0
    fpr = (fp / total_legit * 100) if total_legit else 0.0
    acc = ((tp + tn) / len(results) * 100) if results else 0.0
    high_risk_recall = (
        sum(1 for r in results if r["is_fraud"] and r["level"] == "高") / total_fraud * 100
        if total_fraud
        else 0.0
    )
    ok_results = [r for r in results if not r.get("error")]
    avg_latency = sum(r["latency_ms"] for r in ok_results) / len(ok_results) if ok_results else 0.0
    errors = len(results) - len(ok_results)

    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "correct": 0})
    for r in results:
        by_cat[r["category"]]["total"] += 1
        if r["correct_flag"]:
            by_cat[r["category"]]["correct"] += 1

    return {
        "mode": mode,
        "model_id": model_id,
        "total": len(results),
        "fraud_cases": total_fraud,
        "legit_cases": total_legit,
        "tp": tp,
        "fn": fn,
        "fp": fp,
        "tn": tn,
        "recall_pct": round(recall, 1),
        "high_risk_recall_pct": round(high_risk_recall, 1),
        "precision_pct": round(precision, 1),
        "fpr_pct": round(fpr, 1),
        "accuracy_pct": round(acc, 1),
        "avg_latency_ms": round(avg_latency, 1),
        "errors": errors,
        "by_category": dict(by_cat),
    }


def format_report(summary: dict[str, Any], results: list[dict[str, Any]]) -> str:
    lines = [
        f"# {REPORT_TITLE}",
        "",
        "> **資料聲明**：本報告所有對話截圖與交易情境皆為 100% 模擬虛構資料，不含任何真實個資或客戶資料。",
        "",
        f"- 評估模式：`{summary['mode']}`（模型：`{summary['model_id']}`）",
        f"- 測試總數：{summary['total']} 筆（詐騙 {summary['fraud_cases']} 筆、正常 {summary['legit_cases']} 筆）",
        "",
        "## 核心量化指標",
        "",
        "| 指標 | 數值 | 說明 |",
        "|---|---|---|",
        f"| 詐騙偵測率（Recall） | **{summary['recall_pct']}%** ({summary['tp']}/{summary['fraud_cases']}) | 判定為中／高風險即攔截或警示 |",
        f"| 高風險直接暫緩率 | **{summary['high_risk_recall_pct']}%** | 詐騙案中判定為「高風險」之比例 |",
        f"| 誤報率（FPR） | **{summary['fpr_pct']}%** ({summary['fp']}/{summary['legit_cases']}) | 正常交易被誤判為中／高風險之比例 |",
        f"| 精確度（Precision） | **{summary['precision_pct']}%** | 攔下案件中確實為詐騙之比例 |",
        f"| 整體準確率（Accuracy） | **{summary['accuracy_pct']}%** | 全體正確分類比例 |",
        f"| 平均單筆處理時間 | **{summary['avg_latency_ms']} ms** | 含規則引擎計分與推論 |",
        f"| API 錯誤筆數 | **{summary.get('errors', 0)}** | 錯誤一律保守計為「未攔下」 |",
        "",
        "## 各類別命中情形",
        "",
        "| 類別 | 通過數 / 總數 |",
        "|---|---|",
    ]
    for cat, stat in summary["by_category"].items():
        lines.append(f"| {cat} | {stat['correct']} / {stat['total']} |")

    lines.extend([
        "",
        "## 逐筆明細",
        "",
        "| ID | 來源案例 | 類別 | 實況 | 預測分數 / 等級 | 判別樣態 | 命中特徵 | 結果 |",
        "|---|---|---|---|---|---|---|---|",
    ])
    for r in results:
        gt = "詐騙" if r["is_fraud"] else "正常"
        mark = "OK" if r["correct_flag"] else "MISS"
        lines.append(
            f"| {r['id']} | {r.get('source_case') or '-'} | {r['category']} | {gt} | {r['score']}（{r['level']}） "
            f"| {r['scam_type']} | {' '.join(r.get('hit_ids') or []) or '-'} | {mark} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    global SHOTS_DIR, RESULTS_PATH, REPORT_PATH, REPORT_TITLE
    load_dotenv()
    parser = argparse.ArgumentParser(description="執行轉帳守門員測試集評估")
    parser.add_argument("--mode", choices=["dry-run", "bedrock", "api"], default="dry-run", help="評估模式")
    parser.add_argument("--api-url", default="", help="當 --mode api 時，指定已部署的 API Gateway 網址")
    parser.add_argument("--interval", type=float, default=1.2, help="Bedrock/API 請求間隔秒數（須 >= 1.05）")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 筆（0 代表全部）")
    parser.add_argument("--dataset", default=str(DATASET_PATH), help="測試集 JSON（預設 eval/dataset.json）")
    parser.add_argument("--shots-dir", default=str(SHOTS_DIR), help="截圖資料夾（預設 eval/screenshots）")
    parser.add_argument("--out", default="", help="輸出檔名前綴，例如 eval/report_165（預設 eval/report 與 eval/results）")
    parser.add_argument("--title", default="轉帳守門員模擬測試集評估報告", help="報告標題")
    parser.add_argument("--rules", default="", help="改用指定的規則檔（例如 v0.1 基準用的舊版 fraud_rules.json）")
    parser.add_argument("--legacy", action="store_true", help="bedrock 模式使用 v0.1 舊 prompt（基準對照用）")
    args = parser.parse_args()

    SHOTS_DIR = Path(args.shots_dir)
    REPORT_TITLE = args.title
    if args.out:
        REPORT_PATH = Path(args.out + ".md")
        RESULTS_PATH = Path(args.out.replace("report", "results") + ".json")

    if args.mode in {"bedrock", "api"} and args.interval < 1.05:
        raise SystemExit("為遵守競賽 Bedrock <= 1 RPS 規定，--interval 不可低於 1.05 秒")
    if args.mode == "api" and not args.api_url.strip():
        raise SystemExit("--mode api 必須提供 --api-url")

    data = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    cases = data["cases"][: args.limit] if args.limit > 0 else data["cases"]
    rules = load_rules(args.rules) if args.rules else load_rules()
    checker = URLChecker.from_env()

    bedrock_client = None
    api_limiter = None
    model_id = "rule-engine-dry-run"
    if args.mode == "bedrock":
        bedrock_client = BedrockLLMClient(limiter=RateLimiter(args.interval))
        model_id = bedrock_client.model_id
    elif args.mode == "api":
        api_limiter = RateLimiter(args.interval)
        with urllib.request.urlopen(f"{args.api_url.rstrip('/')}/health", timeout=10) as r:
            health = json.loads(r.read().decode("utf-8"))
        model_id = f"api:{health.get('model_id', 'unknown')}"

    results: list[dict[str, Any]] = []
    for idx, case in enumerate(cases, start=1):
        try:
            res = evaluate_case(
                case,
                rules,
                checker,
                args.mode,
                bedrock_client=bedrock_client,
                api_url=args.api_url.strip(),
                api_limiter=api_limiter,
                legacy=args.legacy,
            )
        except Exception as exc:  # noqa: BLE001
            # 單筆失敗（例如 API 回 400／逾時）不中斷整體評估；保守視為「未攔下」，並在報告中標示
            detail = str(exc)
            if hasattr(exc, "read"):
                try:
                    detail += " " + exc.read().decode("utf-8", "ignore")[:200]
                except Exception:  # noqa: BLE001
                    pass
            res = {
                "id": case["id"],
                "source_case": case.get("source_case", ""),
                "category": case["category"],
                "is_fraud": bool(case["is_fraud"]),
                "expected_min_level": case["expected_min_level"],
                "score": 0,
                "level": "錯誤",
                "scam_type": "錯誤：" + detail[:80].replace("|", "/"),
                "predicted_fraud": False,
                "correct_flag": not bool(case["is_fraud"]),
                "hit_ids": [],
                "matched_urls": [],
                "latency_ms": 0.0,
                "error": True,
            }
        results.append(res)
        print(
            f"[{idx}/{len(cases)}] {res['id']} ({res['category']}) -> "
            f"{res['score']}分 {res['level']}風險 | {'OK' if res['correct_flag'] else 'MISS'}",
            flush=True,
        )

    summary = build_summary(results, args.mode, model_id)
    RESULTS_PATH.write_text(
        json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    REPORT_PATH.write_text(format_report(summary, results), encoding="utf-8")
    print(f"\n評估完成！Recall={summary['recall_pct']}%, FPR={summary['fpr_pct']}%, Accuracy={summary['accuracy_pct']}%")
    print(f"報表已寫入：{REPORT_PATH}")


if __name__ == "__main__":
    main()
