# Transfer Guard 部署與實測指南（2026 臺大 × 華南黑客松）

> **合規提醒**：
> 1. 禁止使用真實個資或真實聊天截圖，請使用 `eval/demo_shots/` 與 `eval/screenshots/` 的虛構圖。
> 2. 禁止對 165 網站寫爬蟲，請人工從政府資料開放平臺下載 CSV。
> 3. AWS 環境將於 **2026/12/4（五）21:00（臺灣時間）自動關閉**，程式碼與評估報告請隨時推上 GitHub。
> 4. 所有 S3 Bucket 保持私有（Block Public Access 全開），Bedrock 請求已內建限流 <= 1 RPS。

---

## 一、先在本機完整啟動（不需 AWS 憑證）

```powershell
# 1. 跑全部單元測試
python -m unittest discover tests -v

# 2. 產生 40 張測試截圖 + 2 張現場 Demo 截圖
python eval/generate_shots.py

# 3. 啟動本機一體化伺服器（同時提供前端網頁與後端 API）
python -m backend.local_server --port 8000
```

打開瀏覽器前往 `http://127.0.0.1:8000/`，右上角會顯示 **「後端已連線（模擬）」**。

---

## 二、接上真實 165 涉詐網站 CSV（人工下載）

1. 前往政府資料開放平臺：`https://data.gov.tw/dataset/176455`（「165反詐騙諮詢專線_遭停止解析涉詐網站」）下載 CSV。
2. 放到專案路徑 `data/165_scam_urls.csv`（此檔案包含公開涉詐網域，無個資；或亦可於 AWS 上傳到私有 S3 Bucket）。
3. 本機啟動伺服器或執行 `python deploy/package_lambda.py` 時會自動偵測並載入。

---

## 三、確認 AWS Bedrock 模型權限

1. 登入活動提供的 AWS Workshop Studio（`us-east-1`）。
2. 前往 **Amazon Bedrock Console → Model access**，確認環境開通哪一個支援圖片輸入（Multimodal）的模型（例如 `anthropic.claude-3-5-sonnet-...` 或 `amazon.nova-pro-v1:0`），**只開通你們要用的那一個**。
3. 在本機終端機匯入暫時憑證（或複製 `.env.example` 為 `.env` 填入）後執行：
   ```powershell
   python scripts/check_bedrock.py --test-model <你們查到的Model_ID>
   ```

---

## 四、部署到 AWS Lambda + API Gateway

### 方式 A：純 Console 手動部署（免安裝 AWS CLI / SAM，約 5 分鐘）
1. 執行打包腳本：
   ```powershell
   python deploy/package_lambda.py
   ```
   會在 `dist/lambda_bundle.zip` 產生完整 Lambda 部署包。
2. 到 **AWS Lambda Console** → **Create function**（Python 3.12）→ 上傳 `dist/lambda_bundle.zip`。
3. 將 Runtime Handler 改為：`backend.lambda_handler.lambda_handler`，Timeout 設為 `30` 秒，Memory 設為 `512` MB。
4. 到 **Configuration → Environment variables** 設定：
   - `LLM_PROVIDER` = `bedrock`
   - `BEDROCK_MODEL_ID` = `<你們的 Model ID>`
   - `BEDROCK_MIN_INTERVAL_SEC` = `1.15`
   - （選用）`ENABLE_TEXTRACT` = `true`
5. 在 Lambda **Permissions (Execution Role)** 加上 `bedrock:InvokeModel`（以及選用的 `textract:DetectDocumentText`）。
6. 到 **API Gateway Console** → 建立 **HTTP API** → 整合剛建好的 Lambda（`ANY /{proxy+}` 與 `GET /health`）→ 在 **CORS** 設定允許 `*`、方法 `GET,POST,PATCH,OPTIONS`、Header `Content-Type`。

### 方式 B：使用 AWS SAM CLI
```powershell
sam build -t deploy/template.yaml
sam deploy --guided --template-file deploy/template.yaml
```

---

## 五、把前端連到 AWS 後端

1. 打開 `prototype/index.html`（本機檔案或透過 `http://127.0.0.1:8000` 開啟都可以）。
2. 點擊底部「**評分規則**」分頁（或直接點右上角狀態膠囊）→ 在「**後端 API 與 AI 連線設定**」貼上 API Gateway URL（結尾不要加斜線）→ 點擊「**儲存並測試連線**」。
   - 亦可直接用網址參數開啟：`prototype/index.html?api=https://xxxx.execute-api.us-east-1.amazonaws.com`
3. 右上角顯示 **「Bedrock AI 已連線」** 後，即可在「轉帳 → 選擇截圖」上傳 `eval/demo_shots/` 的全新自製截圖進行即時 AI 分析！
4. **現場保命開關**：如果 Demo 時現場 Wi-Fi 不穩，點右上角膠囊 →「切換為本機模擬 Fallback」，立刻切回零網路依賴的模擬模式。

---

## 六、跑 40 張測試集取得簡報量化數字

```powershell
# 先跑 3 張確認 Bedrock 正常
python eval/run_eval.py --mode bedrock --interval 1.2 --limit 3

# 確認沒問題後跑完整 40 張（每張間隔 1.2 秒，約 50 秒完成）
python eval/run_eval.py --mode bedrock --interval 1.2
```

執行完後可直接打開 `eval/report.md`，取得 **Recall（偵測率）、FPR（誤報率）、Precision、平均推論時間** 放進一頁簡報。
