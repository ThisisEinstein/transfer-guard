# 轉帳守門員 Transfer Guard — 團隊交接與接續開發指南

> 更新時間：2026/12/03 22:38（距離 **12/4 17:30 交件** 約 19 小時）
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
* **目前線上狀態**：Lambda 線上目前為 `bbox` + IoU 紅框版本（`storage: memory`、`url_count: 4`）；**真實 165 涉詐網站 CSV 已整合進 repo（`url_count: 105,897`）並完成打包驗證，待於 AWS CloudShell 同步更新 Lambda**。

### 3. GitHub 程式碼完成狀態（`ThisisEinstein/transfer-guard` `main`）
* `backend/`：完整 Lambda 後端（`/`、`/health`、`/precheck`、`/analyze`、`/analyze-quiz`、`/talk`、`/cases`、`/cases/{id}`），含 Bedrock `converse` 適配器（**已移除 `us.anthropic.claude-sonnet-5-5` 停用的 `temperature` 參數**、加入 JSON 未跳脫引號修復與失敗自動重試 1 次）、`<= 1 RPS` 限流、圖片座標 `[0, 1]` 正規化、原圖不保存設計，以及本機開發伺服器 `backend/local_server.py`。
* `prototype/index.html`：支援同源直接連線 AWS 後端、一鍵切換「本機模擬 Fallback」保命開關，並將同一對話氣泡重疊的 `bbox: [x1, y1, x2, y2]` 紅框以標準 IoU 合併為單一外框與水平排列編號。
* `eval/`：40 筆全虛構測試集（20 詐騙含 8 大樣態與 2 筆 Prompt Injection `G8` + 20 正常交易）、Pillow 截圖生成器 `eval/generate_shots.py`（含 2 張現場 Demo 專用圖 `eval/demo_shots/`）、限速評估腳本 `eval/run_eval.py`（支援 `--mode dry-run / bedrock / api`）。
* **40 張真實 Bedrock 端到端實測已完成**（報告已存於 `eval/report.md`）：
  * **Recall 100.0% (20/20)**、**高風險直接暫緩率 100.0%**、**FPR 5.0% (1/20)**、**Precision 95.2%**、**Accuracy 97.5% (39/40)**、平均耗時 **5733.7 ms（5.73 秒）**。
  * 唯一誤報：`L16`（健身房課程「續約」誤觸 `C1` 導致 80 分高風險）。
* `data/165_scam_urls.csv` & `backend/url_checker.py`：已整合人工下載之政府資料開放平臺 165 官方涉詐網站 CSV（去重正規化後 **105,893 筆真實網域** + 4 筆示範網域合計 `url_count: 105,897`，純網域無個資），並於 `URLChecker.from_env()` 加入程序記憶體快取避免重複解析。
* `deploy/` & `scripts/`：一鍵打包腳本 `deploy/package_lambda.py`（已驗證可將 `data/165_scam_urls.csv` 一併壓縮至 ~598 KB 套件）、SAM 範本 `deploy/template.yaml`、部署手冊 `deploy/DEPLOY.md`、Bedrock 檢查腳本 `scripts/check_bedrock.py`。
* `tests/`：`tests/test_scoring.py` 與 `tests/test_backend.py` 合計 **26 項單元測試全部通過**。

---

## 二、更新 AWS Lambda 的標準同步指令（約 30 秒）

後續若有更新 `data/165_scam_urls.csv`、後端程式碼或 `prototype/index.html`，進入 **AWS CloudShell**（或有權限的終端機）執行以下指令即可同步線上環境：

```bash
cd ~/transfer-guard
git pull origin main
python3 deploy/package_lambda.py
aws lambda update-function-code --region us-east-1 --function-name transfer-guard-api --zip-file fileb://dist/lambda_bundle.zip
```

---

## 三、下一步要做什麼？（依優先序）

### 1. 立即同步真實 165 涉詐網站 CSV 至線上 Lambda（約 30 秒，程式碼與 CSV 已進 `main`）
在 AWS CloudShell 執行上方「二、更新 AWS Lambda 的標準同步指令」即可完成上線，並用以下指令確認 `url_count` 已變為 `105897`：
```bash
curl -s https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com/health
```
（資料來源：`https://data.gov.tw/dataset/176455`，已人工下載並去重存為 `data/165_scam_urls.csv`，隨 Lambda 一併打包免開 S3。）

### 2. （選做加分，視時間決定）案件持久化 / 精準紅框 / 守護人真實通知 / `L16` 評估
* **DynamoDB 案件持久化**（讓手機端送出的高風險案件，另一台電腦開「銀行端」也能即時看到不消失）：建立只含 Partition Key `id (String)` 的表，加上 Lambda 讀寫權限並設定環境變數 `CASES_TABLE=<表名>`。
* **Amazon Textract 精準實線紅框**（1 行開關，Role 已附權限）：
  ```bash
  aws lambda update-function-configuration --region us-east-1 --function-name transfer-guard-api \
    --environment 'Variables={LLM_PROVIDER=bedrock,BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-5-5,BEDROCK_MIN_INTERVAL_SEC=1.15,ENABLE_TEXTRACT=true}'
  ```
* **SNS 守護人通知**：建立 SNS Topic 訂閱隊友測試信箱，設定 `SNS_TOPIC_ARN=<ARN>`。
* **`L16` 誤報評估**：確認是否維持現狀（於簡報誠實說明 5% FPR）或僅微調 prompt（不動 `rules/fraud_rules.json` 權重與門檻）。

### 3. 準備交件三寶（12/4 17:30 死線）
* **3 分鐘內 Demo 影片**：流程建議「長期往來（媽媽）無感放行 → 上傳全新 `DEMO_ECOMMERCE.png` 或 `DEMO_PROMPT_INJECTION.png` 即時 Bedrock 判讀＋紅框＋抓出 `G8` → 高風險暫緩＋守護人通知 → 銀行端案件卡＋AI 關懷話術＋標記回饋」。
* **一頁橫式 PDF 簡報**：痛點、AWS Serverless 架構、四大亮點（可解釋規則、樣態下限防稀釋、防 Prompt Injection `G8`、原圖不落地隱私）、40 張測試集實測數據、華南銀行落地價值。
* **GitHub 網址與現場 Live Demo 演練**：網路不穩時直接點右上角狀態膠囊切「本機模擬 Fallback」。

### 附錄：重跑 40 張評估腳本指令（已完成一次，供修改後重測用）
```bash
git pull origin main
python eval/generate_shots.py
# 先測 3 張確認雲端正常
python eval/run_eval.py --mode api --api-url https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com --interval 1.2 --limit 3
# 跑完整 40 張（約 55 秒，嚴守 <= 1 RPS）
python eval/run_eval.py --mode api --api-url https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com --interval 1.2
```
