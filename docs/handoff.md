# 轉帳守門員 Transfer Guard — 團隊交接與接續開發指南

> 更新時間：2026/12/03 晚上（v0.2 已上線；距離 **12/4 17:30 交件** 不到一天）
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
* **目前線上狀態**：Lambda 已更新為 **v0.2**，`/health` 顯示 `rules_version: 0.2.0`、`url_count: 105897`、`storage: memory`。

### 3. GitHub 程式碼完成狀態（`ThisisEinstein/transfer-guard` `main`）
* `backend/`：完整 Lambda 後端（`/`、`/health`、`/precheck`、`/analyze`、`/analyze-quiz`、`/talk`、`/cases`、`/cases/{id}`），含 Bedrock `converse` 適配器（**已移除 `us.anthropic.claude-sonnet-5-5` 停用的 `temperature` 參數**、加入 JSON 未跳脫引號修復與失敗自動重試 1 次）、`<= 1 RPS` 限流、圖片座標 `[0, 1]` 正規化、原圖不保存設計，以及本機開發伺服器 `backend/local_server.py`。
* `prototype/index.html`：支援同源直接連線 AWS 後端、一鍵切換「本機模擬 Fallback」保命開關，並將同一對話氣泡重疊的 `bbox: [x1, y1, x2, y2]` 紅框以標準 IoU 合併為單一外框與水平排列編號。
* `eval/`：40 筆全虛構測試集（20 詐騙含 8 大樣態與 2 筆 Prompt Injection `G8` + 20 正常交易）、Pillow 截圖生成器 `eval/generate_shots.py`（含 2 張現場 Demo 專用圖 `eval/demo_shots/`）、限速評估腳本 `eval/run_eval.py`（支援 `--mode dry-run / bedrock / api`）。
* **v0.2（用 165 真實案例改進 AI 判讀）**：
  * `data/165_cases.json`：56 則人工挑選的 165「各縣市每日案例」，手法自行改寫，結果頁會顯示「類似的 165 真實案例」。
  * 規則新增 G10（要驗證碼／密碼）、G11（視訊指導操作網銀）、G12（要證件照）、I5（慫恿借錢投資）、D1（假貸款）與「假貸款」樣態；每項特徵附定義與「不算」的反例。權重與門檻沿用原值。
  * Bedrock 判讀改為 system prompt 快取＋強制 tool use（先逐則轉錄再勾特徵），程式再比對引用原文擋掉幻覺；任何一步失敗都會自動降級回舊的文字 JSON 路徑。
* **實測（真實 Bedrock）**：

  | 測試集 | v0.1 | v0.2 |
  |---|---|---|
  | 自製 40 筆 | Recall 100%、FPR 5%（L16 誤報）、5.7 s | Recall 100%、**FPR 0%**、7.7 s |
  | 165 改編 76 筆 | Recall 100%、FPR 16.7%（4 筆誤報）、4.3 s | Recall 100%、**FPR 0%**、8.4 s |
  | 真假混雜 40 筆（12/4 新增，建好後不改規則） | — | Recall 95.5%（漏 1 筆假門票轉讓）、**FPR 0%**、7.9 s |

  報告：`eval/report.md`、`eval/report_v02.md`、`eval/report_165_v01.md`、`eval/report_165.md`、`eval/report_mix40.md`。簡報請誠實說明測試集由團隊自製。
* `data/165_scam_urls.csv` & `backend/url_checker.py`：已整合人工下載之政府資料開放平臺 165 官方涉詐網站 CSV（去重正規化後 **105,893 筆真實網域** + 4 筆示範網域合計 `url_count: 105,897`，純網域無個資），並於 `URLChecker.from_env()` 加入程序記憶體快取避免重複解析。
* `deploy/` & `scripts/`：一鍵打包腳本 `deploy/package_lambda.py`（已驗證可將 `data/165_scam_urls.csv` 一併壓縮至 ~598 KB 套件）、SAM 範本 `deploy/template.yaml`、部署手冊 `deploy/DEPLOY.md`、Bedrock 檢查腳本 `scripts/check_bedrock.py`。
* `tests/`：`test_scoring.py`、`test_backend.py`、`test_v02.py` 合計 **47 項單元測試全部通過**。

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

### 1. 線上已是 v0.2，改了程式碼才需要重新部署
用上方「二、更新 AWS Lambda 的標準同步指令」，再用 `curl -s https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com/health` 確認 `rules_version` 與 `url_count`。

### 2. （選做加分，視時間決定）案件持久化 / 精準紅框 / 守護人真實通知
* **DynamoDB 案件持久化**（讓手機端送出的高風險案件，另一台電腦開「銀行端」也能即時看到不消失）：建立只含 Partition Key `id (String)` 的表，加上 Lambda 讀寫權限並設定環境變數 `CASES_TABLE=<表名>`。
* **Amazon Textract 精準實線紅框**（1 行開關，Role 已附權限）：
  ```bash
  aws lambda update-function-configuration --region us-east-1 --function-name transfer-guard-api \
    --environment 'Variables={LLM_PROVIDER=bedrock,BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-5-5,BEDROCK_MIN_INTERVAL_SEC=1.15,ENABLE_TEXTRACT=true}'
  ```
* **SNS 守護人通知**：建立 SNS Topic 訂閱隊友測試信箱，設定 `SNS_TOPIC_ARN=<ARN>`。

### 3. 準備交件三寶（12/4 17:30 死線）
* **3 分鐘內 Demo 影片**：流程建議「長期往來（媽媽）無感放行 → 上傳全新 `DEMO_ECOMMERCE.png` 或 `DEMO_PROMPT_INJECTION.png` 即時 Bedrock 判讀＋紅框＋抓出 `G8` → 高風險暫緩＋守護人通知 → 銀行端案件卡＋AI 關懷話術＋標記回饋」。
* **一頁橫式 PDF 簡報**：痛點、AWS Serverless 架構、四大亮點（可解釋規則、樣態下限防稀釋、防 Prompt Injection `G8`、原圖不落地隱私）、165 真實案例驅動的 v0.1 → v0.2 對照數據（FPR 16.7% → 0%）、華南銀行落地價值。
* **GitHub 網址與現場 Live Demo 演練**：網路不穩時直接點右上角狀態膠囊切「本機模擬 Fallback」。

### 附錄：重跑評估指令（在 CloudShell 執行，嚴守 <= 1 RPS）
截圖已 commit 在 `eval/screenshots_40/` 與 `eval/screenshots_165/`，CloudShell 沒有 Pillow 也能跑。
```bash
git pull origin main
API=https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com
# 先測 3 筆確認雲端正常
python3 eval/run_eval.py --mode api --api-url $API --interval 1.2 --shots-dir eval/screenshots_40 --limit 3 --out /tmp/smoke_report
# 自製 40 筆（約 5 分鐘）
python3 eval/run_eval.py --mode api --api-url $API --interval 1.2 --shots-dir eval/screenshots_40 --out eval/report_v02
# 165 改編 76 筆（約 11 分鐘）
python3 eval/run_eval.py --mode api --api-url $API --interval 1.2 --dataset eval/dataset_165.json --shots-dir eval/screenshots_165 --out eval/report_165
```
