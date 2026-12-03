"""本機開發伺服器：同時提供 prototype/ 靜態頁面與後端 Lambda API。

執行方式：
  python -m backend.local_server --port 8000
開啟瀏覽器：
  http://127.0.0.1:8000/
"""
from __future__ import annotations

import argparse
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from backend.lambda_handler import lambda_handler

ROOT_DIR = Path(__file__).resolve().parent.parent
PROTOTYPE_HTML = ROOT_DIR / "prototype" / "index.html"


def load_dotenv(env_path: Path | None = None) -> None:
    """不依賴第三方套件讀取專案根目錄 .env（不覆蓋已存在之系統環境變數）。"""
    target = env_path or (ROOT_DIR / ".env")
    if not target.is_file():
        return
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


class LocalDevHandler(BaseHTTPRequestHandler):
    """將 API 路由導向 lambda_handler，其餘靜態路由回傳 prototype/index.html。"""

    def log_message(self, format: str, *args) -> None:
        # 保留精簡存取紀錄，不紀錄請求 body（避免任何圖片資料落盤）
        print(f"[local_server] {self.address_string()} - {format % args}")

    def _dispatch_api(self, method: str) -> None:
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length).decode("utf-8") if length > 0 else ""
        event = {
            "httpMethod": method,
            "path": parsed.path,
            "headers": dict(self.headers),
            "body": body,
            "isBase64Encoded": False,
        }
        resp = lambda_handler(event)
        self.send_response(int(resp.get("statusCode", 200)))
        for k, v in (resp.get("headers") or {}).items():
            self.send_header(k, v)
        self.end_headers()
        raw = (resp.get("body") or "").encode("utf-8")
        if raw:
            self.wfile.write(raw)

    def _serve_html(self) -> None:
        if not PROTOTYPE_HTML.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "prototype/index.html not found")
            return
        data = PROTOTYPE_HTML.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:
        self._dispatch_api("OPTIONS")

    def do_GET(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path in {"/", "/prototype", "/prototype/index.html", "/index.html"}:
            self._serve_html()
            return
        self._dispatch_api("GET")

    def do_POST(self) -> None:
        self._dispatch_api("POST")

    def do_PATCH(self) -> None:
        self._dispatch_api("PATCH")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="轉帳守門員本機開發伺服器")
    parser.add_argument("--host", default="127.0.0.1", help="監聽主機（預設 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8000, help="監聽埠號（預設 8000）")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), LocalDevHandler)
    print(f"Transfer Guard 本機伺服器啟動：http://{args.host}:{args.port}/")
    print("按 Ctrl+C 結束伺服器")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n伺服器已關閉")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
