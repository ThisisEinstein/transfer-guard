"""檢查本機 AWS 憑證與 Bedrock 可用多模態模型，並可執行一次極簡連線測試。

執行：
  python scripts/check_bedrock.py
  python scripts/check_bedrock.py --test-model <model_id>
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.local_server import load_dotenv  # noqa: E402


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="檢查 AWS 憑證與 Bedrock 模型存取狀態")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"), help="AWS Region")
    parser.add_argument("--test-model", default=os.environ.get("BEDROCK_MODEL_ID", ""), help="測試推論之 Model ID")
    args = parser.parse_args()

    try:
        import boto3  # type: ignore
    except ImportError:
        print("尚未安裝 boto3，請先執行：pip install boto3")
        raise SystemExit(1)

    sts = boto3.client("sts", region_name=args.region)
    try:
        ident = sts.get_caller_identity()
        print(f"AWS 憑證有效（Account: {ident['Account']}, ARN 尾碼: ...{ident['Arn'][-18:]}）")
    except Exception as exc:
        print(f"無法取得 AWS 憑證（{type(exc).__name__}）：請先設定 AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN")
        raise SystemExit(1)

    bedrock = boto3.client("bedrock", region_name=args.region)
    resp = bedrock.list_foundation_models(byOutputModality="TEXT")
    multimodal = [
        m for m in resp.get("modelSummaries", [])
        if "IMAGE" in (m.get("inputModalities") or [])
    ]
    print(f"\n在 {args.region} 支援圖片輸入（多模態）的模型（共 {len(multimodal)} 個，實際可用以 Console Model access 為準）：")
    for m in multimodal:
        print(f"  - {m.get('modelId')}  ({m.get('providerName')} / {m.get('modelName')})")

    if args.test_model:
        print(f"\n正在對 {args.test_model} 進行一次純文字 smoke test...")
        rt = boto3.client("bedrock-runtime", region_name=args.region)
        out = rt.converse(
            modelId=args.test_model,
            messages=[{"role": "user", "content": [{"text": "請只回覆 OK"}]}],
            inferenceConfig={"maxTokens": 16, "temperature": 0.0},
        )
        reply = out["output"]["message"]["content"][0]["text"]
        print(f"模型回應正常：{reply!r}")


if __name__ == "__main__":
    main()
