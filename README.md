# 相簿短片剪輯室（Google 相簿 Picker / MCP × 自動剪輯 × Google 雲端硬碟）

這是一套專為手機與雲端環境設計的開源短片剪輯系統，將以下三個環節整合成單一服務：

1. **Google 相簿串接（Picker API + 外部 MCP 橋接）**
   - 依循 Google 2025 年 3 月 31 日後新政策，內建官方 **Google Photos Picker API**（OAuth 授權後開啟 Google 選取頁勾選照片與影片）。
   - 同時支援透過 `EXTERNAL_GPHOTOS_MCP_URL` 橋接外部社群 MCP（例如 [`savethepolarbears/google-photos-mcp`](https://github.com/savethepolarbears/google-photos-mcp)）。
2. **真實 H.264 / AAC MP4 剪輯引擎**
   - 使用 **PyAV + Pillow**（無需另裝 `ffmpeg` 或 `numpy`），支援自動校正手機直拍旋轉（display matrix rotation）、Ken Burns 微縮放、模糊背景智慧防裁切、淡入淡出／滑動／硬切轉場、繁體中文標題疊加與原音淡入淡出混音。
3. **Google 雲端硬碟自動歸檔**
   - 預設輸出資料夾：**`google 相簿影片生成器`**
   - 連結：[https://drive.google.com/drive/folders/12PJ1ntGZ9ha0JchgG8TrUsZ7dygSMIsM](https://drive.google.com/drive/folders/12PJ1ntGZ9ha0JchgG8TrUsZ7dygSMIsM)
   - 本機／VM 若已登入 `gdrive` CLI 會自動啟用 CLI 模式；部署到雲端後則自動切換為 OAuth Drive REST API v3 模式。
4. **內建 MCP Server（雙傳輸模式）**
   - 遠端 Streamable HTTP：`POST /mcp`（可直接掛載到支援自訂 MCP 的 AI 助理）
   - 本地 stdio：`python3 -m app.mcp_server`

---

## 一、Google Cloud Console 授權設定（5 分鐘）

因為 Google Photos Picker API 與 Google Drive API 都需要你自己擁有的 OAuth 2.0 憑證：

1. 前往 [Google Cloud Console](https://console.cloud.google.com/) 建立專案（或選用既有專案）。
2. 在「**API 和服務 → 程式庫**」中分別啟用：
   - **Google Photos Picker API**（注意不要選成 Google Picker API）
   - **Google Drive API**
3. 設定「**OAuth 同意畫面**」（External → 在測試使用者中加入你的 Gmail）。
4. 建立「**憑證 → OAuth 用戶端 ID → 網頁應用程式**」：
   - 授權重新導向 URI 填入：
     - 本機測試：`http://localhost:8080/api/auth/google/callback`
     - 雲端部署：`https://你的網域/api/auth/google/callback`
5. 記下 `Client ID` 與 `Client Secret`，填入 `.env` 或雲端平台的環境變數。

> **重要提醒**：Google 停止了第三方直接掃描整個相簿庫的舊權限，因此每次匯入新素材時，系統會開啟 Google 官方選取頁讓你手動勾選照片／影片；另外一次授權會同時取得 `photospicker.mediaitems.readonly` 與 `drive.file` 權限，可直接把剪好的短片傳回雲端硬碟。

---

## 二、雲端一鍵部署（手機隨時打開可用）

### 方式 A：Zeabur / Railway（最簡單）
1. 將本資料夾內容推送到你的 GitHub 儲存庫。
2. 在 Zeabur 或 Railway 新增服務並匯入該儲存庫（會自動偵測 `Dockerfile`）。
3. 設定環境變數（參考 `.env.example`）：
   - `BASE_URL=https://你的服務網址`
   - `GOOGLE_CLIENT_ID=...`
   - `GOOGLE_CLIENT_SECRET=...`
   - `GOOGLE_REDIRECT_URI=https://你的服務網址/api/auth/google/callback`
   - `GDRIVE_OUTPUT_FOLDER_ID=12PJ1ntGZ9ha0JchgG8TrUsZ7dygSMIsM`
4. 部署完成後，手機瀏覽器打開服務網址，即可連接 Google 相簿、挑素材、5 秒出片並自動上傳至「**google 相簿影片生成器**」。

### 方式 B：Google Cloud Run
```bash
gcloud run deploy google-photos-video-studio \
  --source . \
  --region asia-east1 \
  --allow-unauthenticated \
  --memory 2Gi \
  --set-env-vars "GDRIVE_OUTPUT_FOLDER_ID=12PJ1ntGZ9ha0JchgG8TrUsZ7dygSMIsM"
```
部署後再補上 `BASE_URL`、`GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET` 與 `GOOGLE_REDIRECT_URI`。

### 方式 C：本機 Docker
```bash
cp .env.example .env
# 編輯 .env 填入 Google OAuth 憑證
docker compose up --build -d
```

---

## 三、內建 MCP 工具清單（`POST /mcp` 或 `python3 -m app.mcp_server`）

| 工具名稱 | 功能說明 |
| --- | --- |
| `studio_status` | 查詢 Google 相簿 Picker、外部 MCP 與 Google 雲端硬碟連線狀態 |
| `google_photos_start_picker` | 建立 Google Photos Picker session，回傳手機可開啟的 `picker_uri` |
| `google_photos_poll_and_import` | 檢查勾選狀態並下載匯入已選照片／影片 |
| `gdrive_list_media` | 列出 Google 雲端硬碟指定資料夾中的媒體檔 |
| `gdrive_import_folder` | 將雲端硬碟資料夾內的照片與影片匯入剪輯室 |
| `render_short_video` | 剪輯 H.264/AAC MP4 短片（支援秒數、比例、風格、轉場、中文標題與自動上傳） |
| `upload_video_to_gdrive` | 上傳成品影片至「google 相簿影片生成器」資料夾 |

MCP 設定範本見 `mcp_config.example.json`。

---

## 四、專案結構

```text
google-photos-video-studio/
├── app/
│   ├── config.py             # 環境變數與 .env 載入
│   ├── video_engine.py       # PyAV + Pillow H.264/AAC 剪輯引擎
│   ├── google_photos_mcp.py  # Google Photos Picker API + 外部 MCP 橋接
│   ├── gdrive_service.py     # gdrive CLI / OAuth Drive REST 雙模式整合
│   ├── mcp_server.py         # 內建 MCP Server (Streamable HTTP + stdio)
│   └── main.py               # FastAPI 網頁 API 與 /mcp 端點
├── static/
│   ├── index.html            # 手機優先繁中剪輯室介面
│   ├── styles.css            # 溫潤暗色剪輯室樣式
│   └── app.js                # 互動邏輯、輪詢進度與預覽下載
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── .env.example
└── mcp_config.example.json
```
