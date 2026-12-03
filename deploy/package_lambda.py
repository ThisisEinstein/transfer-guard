"""一鍵打包 AWS Lambda 部署壓縮檔（dist/lambda_bundle.zip）。

包含：
- backend/
- scoring/
- rules/
- prototype/
- data/165_scam_urls.csv、data/165_cases.json（若存在時一併打包，方便未接 S3 時直接使用）
絕不打包 .env、憑證、測試截圖或隱藏設定檔。
"""
from __future__ import annotations

import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DIST_ZIP = ROOT_DIR / "dist" / "lambda_bundle.zip"
INCLUDE_DIRS = ["backend", "scoring", "rules", "prototype"]
OPTIONAL_FILES = [ROOT_DIR / "data" / "165_scam_urls.csv", ROOT_DIR / "data" / "165_cases.json"]


def _should_skip(path: Path) -> bool:
    parts = set(path.parts)
    if "__pycache__" in parts or ".git" in parts:
        return True
    if path.suffix in {".pyc", ".pyo", ".pem", ".key"}:
        return True
    if path.name.startswith(".env"):
        return True
    return False


def build_bundle(out_path: Path = DIST_ZIP) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder in INCLUDE_DIRS:
            base = ROOT_DIR / folder
            for file_path in sorted(base.rglob("*")):
                if file_path.is_file() and not _should_skip(file_path):
                    arcname = file_path.relative_to(ROOT_DIR).as_posix()
                    zf.write(file_path, arcname)
                    added += 1
        for opt in OPTIONAL_FILES:
            if opt.is_file():
                zf.write(opt, opt.relative_to(ROOT_DIR).as_posix())
                added += 1
    print(f"已打包 {added} 個檔案至：{out_path} ({out_path.stat().st_size:,} bytes)")
    return out_path


if __name__ == "__main__":
    build_bundle()
