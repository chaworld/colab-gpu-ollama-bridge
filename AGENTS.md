# AGENTS.md — Coding Agent 自動部署與操作手冊

本檔案供所有 Coding Agent（Antigravity、Claude Code、Codex、Cursor、Gemini CLI 等）直接閱讀與執行。

## 核心原則：人只負責登入，其餘全程自動化

當使用者請你協助設定、啟動、切換模型或關閉 Google Colab GPU 算力橋接時，**由你（Agent）自動完成所有安裝、設定、開機、部署、建通道與驗證步驟**；**唯一需要人類介入的環節只有「首次 Google OAuth 授權登入」**（以及確認是否改用小模型／選擇 GPU 預算，若使用者未明確說明）。

**嚴禁行為**：
- 絕對不要嘗試繞過或自動化 Google 帳號登入與 OAuth 同意畫面；必須把授權連結交給人類親自操作並貼回授權碼。
- 絕對不要把使用者的 OAuth Token、授權碼、SSH 私鑰或 `sessions.json` 寫入此倉庫或印到公開紀錄中。
- 絕對不要在未告知使用者費用的情況下重複開啟多個閒置 GPU VM（先檢查 `sessions`）。

---

## 標準自動化執行流程（Step-by-Step）

### Step 1：環境與登入狀態盤點（全自動）
執行：
```bash
python agent_bootstrap.py check
```
檢視回傳的 JSON：
1. **若 `uv` 為 `null`**：
   - Windows：`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
   - macOS / Linux：`curl -LsSf https://astral.sh/uv/install.sh | sh`
2. **若 `colab_exe` 或 `colab_venv_python` 為 `null`**：
   - 執行：`uv tool install google-colab-cli`
   - 完成後再跑一次 `python agent_bootstrap.py check` 確認已偵測到 `colab_exe` 與 `colab_venv_python`。
3. **檢查本機連接埠**：
   - 記下 JSON 中的 `recommended_local_port`（若本機已有 Ollama 佔用 `11434`，會自動建議 `11435`，避免衝突；除非使用者正在重連同一條現有通道）。

---

### Step 2：Google Colab 一次性授權（唯一需要人類的步驟）
查看 Step 1 JSON 的 `authenticated`：
- 若 **`authenticated == true`**：**完全跳過本步驟**，直接進 Step 3！
- 若 **`authenticated == false`**：
  1. 在背景（可傳入 stdin 的互動任務）啟動 `colab whoami`。
  2. 指令會印出一段 `https://accounts.google.com/o/oauth2/auth?...` 連結，並停在 `Enter the authorization code:` 等待輸入。
  3. **立刻暫停操作**，把該完整授權連結（不要包在反引號內，讓使用者可以直接點擊）提供給使用者，請使用者：
     - 用瀏覽器登入自己的 Google Colab 帳號並點選允許
     - 將頁面顯示的 **授權碼（authorization code）** 複製貼回對話框
  4. 收到人類貼回的授權碼後，送入 `colab whoami` 的 stdin（尾端補換行 `\n`），確認回傳 `Auth provider: oauth2` 且 exit code 為 `0`。
  5. 再次執行 `python agent_bootstrap.py check` 取得使用者的 `usage`（Compute Units 餘額）與 `sessions`。

---

### Step 3：自動配發 GPU 並部署 Ollama 模型（全自動）
1. **先檢查 `sessions`**：
   - 若已存在同名活躍 session（例如 `gemma4`），優先詢問或以 `--reuse-existing` 沿用，不要重複開機浪費點數。
2. **依帳號額度與模型選擇 GPU 順序**：
   - 預設模型為 `gemma4:31b`（或依使用者指定的 `--model`）。
   - **付費帳號（Compute Units > 0）**：
     - 若使用者偏好省點數／長時間掛著對話：優先 `--gpus L4`（實測 ~2.73 CU/hr，24GB VRAM 可 100% GPU 跑 31B）。
     - 若使用者要最強算力／最速／長 Context：使用 `--gpus A100,G4,L4`（若機房 503 滿載會自動降級到下一個可用 GPU）。
   - **免費帳號（Compute Units == 0，僅能開 T4 16GB）**：
     - 提醒使用者 T4 只有 16GB 塞不下 `gemma4:31b`（~20GB，會掉到 CPU 僅 2–4 tok/s），詢問是否改跑較適合 16GB 的模型（如 `gemma4:12b` 或 `qwen3:14b`），確認後以 `--gpus T4 --model <model>` 執行。
3. 執行自動開機與遠端部署：
   - **Ollama 後端（預設 `gemma4:31b`，埠號 `11434`，部署最快 1–2 分鐘）**：
     ```bash
     python agent_bootstrap.py provision -s gemma4 --backend ollama --gpus A100,G4,L4 --model gemma4:31b
     ```
   - **vLLM 後端（適合 Coding LLM 如 `Muse-Glimmer-1.5-30B`，埠號 `8000`，含 Tool Calling / Reasoning Parser 與 Blackwell NVFP4 + DFlash-2 自動偵測）**：
     ```bash
     python agent_bootstrap.py provision -s muse --backend vllm --gpus G4,A100,L4 --served-name muse-glimmer-1.5 --timeout 600
     ```
   - 注意：拉取 17–20GB 模型或首次安裝 vLLM nightly 約需 2–6 分鐘，請給予足夠逾時時間，勿過早中斷。若 Colab 機房對所有 GPU 回傳 `HTTP 503`，請明確回報使用者目前機房暫時滿載並詢問是否稍後重試（可先跑一次 CPU 探測驗證非帳號問題）。

---

### Step 4：啟動加密本機通道（全自動，背景常駐）
**重要**：請務必使用本倉庫的 `agent_bootstrap.py tunnel`（底層呼叫 `colab_ssh_bridge.py`），**不要直接執行 `colab ssh` 或手寫 OpenSSH `ProxyCommand`**（在 Windows 上會因 stdio 文字模式與 SSL 雙執行緒阻塞在 SSH KEX 階段）。

以背景常駐行程（daemon）執行：
```bash
# Ollama 後端（remote-port 11434）
python agent_bootstrap.py tunnel -s gemma4 --bind 127.0.0.1 --local-port <recommended_local_port> --remote-port 11434

# vLLM 後端（remote-port 8000）
python agent_bootstrap.py tunnel -s muse --bind 127.0.0.1 --local-port 8000 --remote-port 8000
```
- 腳本會自動建立專用免密碼金鑰 `~/.ssh/id_ed25519_colab`，並內建斷線 3 秒自動重連與 25 秒 SSH 心跳。
- 等待 log 出現 `Forwarding http://127.0.0.1:<port> -> Colab(...)` 即可進入驗證。

---

### Step 5：自動端對端推論驗證並回報（全自動）
執行：
```bash
# Ollama 後端
python agent_bootstrap.py verify --backend ollama --local-port <port> --model <model>

# vLLM 後端
python agent_bootstrap.py verify --backend vllm --local-port 8000 --model muse-glimmer-1.5
```
確認回傳 JSON 中：
- `reply` 非空字串
- `tok_per_sec` 正常
- `running_models[0].size_vram_bytes` 與 `size_bytes` 接近（確認 100% GPU 載入）

回報使用者以下資訊：
1. 本機可用端點：`http://127.0.0.1:<port>`（Ollama 原生）與 `http://127.0.0.1:<port>/v1`（OpenAI 相容）。
2. 目前開啟的 GPU 型號、VRAM 載入狀態、實測 tok/s 與目前費率（`CU/hr`）。
3. 提醒使用者：**不用時請直接對 Agent 說「幫我關掉 Colab」或執行 `python agent_bootstrap.py stop -s gemma4`**，避免閒置持續消耗 Compute Units。

---

## 常用後續指令（使用者要求時由 Agent 執行）

- **切換其他模型**：通道連通狀態下，直接在本機執行 `ollama pull <model>`（若本機埠非 11434，先設 `OLLAMA_HOST=http://127.0.0.1:<port>`）。
- **轉發其他遠端服務（vLLM / ComfyUI / Gradio）**：
  ```bash
  python agent_bootstrap.py tunnel -s gemma4 --local-port <local_port> --remote-port <remote_port>
  ```
- **關機停扣點**：
  ```bash
  python agent_bootstrap.py stop -s gemma4
  ```
  並同時終止背景的 `tunnel` daemon 行程，確認 `colab usage` 顯示 `Active assignments: 0`。
