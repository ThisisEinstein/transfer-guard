# 轉帳守門員 Transfer Guard — 團隊交接與接續開發指南

> 更新時間：2026/12/03 18:28（距離 **12/4 17:30 交件** 約 23 小時）
> **安全提醒**：本文件不含任何 AWS 憑證、Access Code 或真實個資；AWS 環境將於 **12/4（五）21:00** 自動關閉並清空資料，任何修改請隨時推回 GitHub。

---

## 一、目前已完成到哪裡？（線上已可直接使用）

### 1. 線上測試網址（零設定、免金鑰、手機／電腦直開）
* **網址**：`https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com/`
* 打開直接載入前端介面並自動連線後端 **AWS Bedrock（`us.anthropic.claude-sonnet-5-5`）**，上傳截圖即可真實 AI 判讀，完全不需使用者貼上網址或金鑰。

### 2. AWS 上已建立的資源（區域：`us-east-1`）
* **IAM Role**：`transfer-guard-lambda-role`（最小權限：`AWSLambdaBasicExecutionRole` + `bedrock:InvokeModel` + `textract:DetectDocumentText`）
* **AWS Lambda**：`transfer-guard-api`（Python 3.12、512 MB、30 秒、`BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-5-5`、`BEDROCK_MIN_INTERVAL_SEC=1.15`）
* **HTTP API Gateway**：`transfer-guard-http-api`（已設定 CORS，直接作為前後端統一入口）

### 3. GitHub 程式碼完成狀態（`ThisisEinstein/transfer-guard` `main`）
* `backend/`：完整 Lambda 後端（`/health`、`/precheck`、`/analyze`、`/analyze-quiz`、`/talk`、`/cases`、`/cases/{id}`），含 Bedrock `converse` 適配器（已移除 Claude Sonnet 5.5 停用的 `temperature` 參數、加入 JSON 未跳脫引號修復與失敗自動重試 1 次）、<= 1 RPS 限流、圖片座標 `[0, 1]` 正規化、原圖不保存設計，以及本機開發伺服器 `backend/local_server.py`。
* `prototype/index.html`：支援同源直接連線 AWS 後端、一鍵切換「本機模擬 Fallback」保命開關，並將同一對話氣泡重疊的紅框合併為單一外框與水平排列編號。
* `eval/`：40 筆全虛構測試集（20 詐騙含 8 大樣態與 2 筆 Prompt Injection `G8` + 20 正常交易）、Pillow 截圖生成器 `eval/generate_shots.py`（含 2 張現場 Demo 專用圖 `eval/demo_shots/`）、限速評估腳本 `eval/run_eval.py`（支援 `--mode dry-run / bedrock / api`）。
* `deploy/` & `scripts/`：一鍵打包腳本 `deploy/package_lambda.py`、SAM 範本 `deploy/template.yaml`、部署手冊 `deploy/DEPLOY.md`、Bedrock 檢查腳本 `scripts/check_bedrock.py`。
* `tests/test_backend.py`：後端與測試集自動化測試（與 `tests/test_scoring.py` 合計 25 項單元測試全部通過）。

### 4. 已知待處理問題（接手優先看這裡）
* **自行上傳截圖的紅框位置仍不準確**：內建示範截圖（`SHOTS`）會依 canvas 排版計算精準紅框，但自行上傳的新截圖目前仰賴 LLM 估計 `box` 比例座標，實測位置仍有偏移／不精準。建議後續優先處理：
  * **解法 A（推薦）**：於 Lambda 環境變數開啟 `ENABLE_TEXTRACT=true`（IAM Role 已預先附上 `textract:DetectDocumentText` 權限），由 Amazon Textract 抓取精準文字座標；若要更精準也可檢查 `backend/aws_extras.py` 的中文字串比對邏輯（Textract 對中文支援度請先單張實測確認）。
  * **解法 B**：若模型或 OCR 座標仍易偏移，可改為對自行上傳的截圖僅顯示「引文列表與原圖預覽」，或改以文字標籤強調引文。

---

## 二、先同步最新修正到 AWS Lambda（30 秒）

最新一版修復了「紅框重疊／裁切」並新增 `eval/run_eval.py --mode api`。接手的隊友進 **AWS CloudShell**（或有權限的終端機）貼這幾行即可同步線上環境：

```bash
cd ~/transfer-guard
git pull origin main
python3 deploy/package_lambda.py
aws lambda update-function-code --region us-east-1 --function-name transfer-guard-api --zip-file fileb://dist/lambda_bundle.zip
```

---

## 三、下一步要做什麼？（依優先序）

### 1. 跑出 40 張截圖的真實 Bedrock 評估數據（約 2 分鐘，簡報最關鍵數字）
**完全不需要本機放 AWS 憑證或裝 `boto3`**，直接打線上 API 跑（內建 1.2 秒間隔，遵守 ≤ 1 RPS）：

```bash
git pull origin main
python eval/generate_shots.py
# 先測 3 張確認雲端正常
python eval/run_eval.py --mode api --api-url https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com --interval 1.2 --limit 3
# 跑完整 40 張（約 55 秒）
python eval/run_eval.py --mode api --api-url https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com --interval 1.2
```
跑完打開 `eval/report.md`，檢視真實 **Recall（偵測率）、FPR（誤報率）、Precision、平均耗時**，有漏抓再微調 prompt（記得同步 `scoring/scoring.py` 與 `prototype/index.html`）並 push 上 GitHub。

### 2. 載入真實 165 官方涉詐網站 CSV（約 5 分鐘）
目前後端 `url_count` 是內建的 4 個虛構網域：
1. 人工到政府資料開放平臺下載 CSV（不可寫爬蟲）：`https://data.gov.tw/dataset/176455`
2. 存成 `transfer-guard/data/165_scam_urls.csv`
3. 重跑 `python3 deploy/package_lambda.py` 並執行 `aws lambda update-function-code ...`（腳本會自動把 CSV 包進 Lambda，不需額外開 S3）。

### 3. （選做加分，有時間再接）精準紅框 / 案件持久化 / 守護人真實通知
* **Amazon Textract 精準實線紅框**（最快，1 行開關，Role 已附權限）：
  ```bash
  aws lambda update-function-configuration --region us-east-1 --function-name transfer-guard-api \
    --environment 'Variables={LLM_PROVIDER=bedrock,BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-5-5,BEDROCK_MIN_INTERVAL_SEC=1.15,ENABLE_TEXTRACT=true}'
  ```
* **DynamoDB 案件持久化**（讓手機端送出的高風險案件，另一台電腦開「銀行端」也能即時看到不消失）：建立只含 Partition Key `id (String)` 的表，加上 Lambda 讀寫權限並設定環境變數 `CASES_TABLE=<表名>`。
* **SNS 守護人通知**：建立 SNS Topic 訂閱隊友測試信箱，設定 `SNS_TOPIC_ARN=<ARN>`。

### 4. 更新 `README.md` 與準備交件三寶（明天 12/4 13:30–17:00，死線 17:30）
* **3 分鐘內 Demo 影片**：流程建議「長期往來（媽媽）無感放行 → 上傳全新 `DEMO_ECOMMERCE.png` 或 `DEMO_PROMPT_INJECTION.png` 即時 Bedrock 判讀＋紅框＋抓出 `G8` → 高風險暫緩＋守護人通知 → 銀行端案件卡＋AI 關懷話術＋標記回饋」。
* **一頁橫式 PDF 簡報**：痛點、AWS Serverless 架構、四大亮點（可解釋規則、樣態下限防稀釋、防 Prompt Injection `G8`、原圖不落地隱私）、40 張測試集實測數據、華南銀行落地價值。
* **現場 Live Demo 演練（17:30–19:30 全隊到場）**：測試網路不穩時直接點右上角狀態膠囊切「本機模擬 Fallback」。
