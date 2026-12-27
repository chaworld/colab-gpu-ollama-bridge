# Colab GPU Ollama Bridge（將 Google Colab GPU 算力安全接回本機）

自己的電腦沒有夠力的顯卡，也能用 Google Colab 的 GPU 跑大模型，並像本機服務一樣使用。

Run Ollama, vLLM or your own service on a Google Colab GPU and use it from your own machine as if it were local, through Colab's official encrypted SSH tunnel. Paid Colab compute units are required.

透過 Google 官方 **`google-colab-cli`** 與自研非同步 **Tornado TCP ↔ WebSocket 橋接器**，在本機直接啟動 Google Colab GPU 執行階段（`L4 / A100 / G4 / H100`），部署 Ollama（預設 `gemma4:31b`，亦支援任意 Ollama 模型或自訂埠號服務），並以 **官方 SSH 加密通道** 將算力安全轉發回本機 `http://127.0.0.1:11434`。

> **使用前先確認**：Google 帳號必須有付費運算單元（Compute Units，例如 Colab Pro），免費帳號不能使用。雲端主機只要開著就會扣點，用完一定要關機。

## 一鍵安裝：直接複製貼給你的 Coding Agent（人只要登入）

支援 **Antigravity、Claude Code、Codex、Cursor、Gemini CLI** 等任何具終端機能力的 Coding Agent，直接複製以下內容貼給你的 Agent：

```text
請先 clone https://github.com/chaworld/colab-gpu-ollama-bridge，閱讀裡面的 AGENTS.md 後，用 agent_bootstrap.py 幫我把 Google Colab GPU 算力接回本機跑 gemma4:31b。所有安裝與設定都請你自動完成，需要 Google 登入時，請叫我在自己的終端機執行 colab whoami，授權碼我只會貼在那個終端機，不會貼進對話；等我說完成後，你再跑一次 check。
```

**你要做的只有登入一次**，流程如下：
1. Agent 會自動裝好 `google-colab-cli`，接著請你**在自己的終端機執行 `colab whoami` 登入** → 授權碼只貼在那個終端機，**不要貼進對話**，完成後跟 Agent 說一聲。
2. 之後 Agent 會全自動開 GPU、部署模型、建加密通道並跑完推論測速，直接交給你可用的 `http://127.0.0.1:11434`（與 `/v1`）端點。
3. 用完只要跟 Agent 說「**幫我關掉 Colab 停止扣點**」即可。

---

## 核心特色
- **交給 Coding Agent 全自動設定（人只負責登入）**：內建 `AGENTS.md`、`CLAUDE.md`、標準 Agent Skill 與跨平台 `agent_bootstrap.py`，任何人把專案交給自己的 Coding Agent，就能自動裝工具、開卡、拉模型、建通道與測速，你只需要登入一次 Google。
- **不需額外付費工具、零公網暴露**：不需 ngrok、Cloudflare Tunnel 或第三方帳號，不暴露任何公開 URL，遠端與本機皆僅監聽 `127.0.0.1`。
- **完整支援 Windows / macOS / Linux**：補齊 `google-colab-cli` 在 Windows 下 OpenSSH `ProxyCommand` 阻塞的缺陷，並內建斷線 3 秒自動重連。
- **同時支援 Ollama 與 OpenAI `/v1` API**：本機 `ollama run`、Python `openai` SDK、VS Code（Cline / Continue）、Open WebUI、Cherry Studio 皆可直接無縫接入。
- **VRAM 自動調校**：遠端部署腳本會依偵測到的 GPU 記憶體自動調整 Context 長度、Flash Attention 與 `q8_0` KV Cache，讓 `gemma4:31b`（~20 GB）可在 24GB L4 上以 **100% GPU 零 CPU 溢位** 穩定執行。

---

## 一、系統架構

### 1. 架構流程圖

```mermaid
flowchart LR
    subgraph Local["本機電腦 (Windows / macOS / Linux)"]
        Client["本機客戶端<br/>ollama CLI / Python OpenAI SDK<br/>Open WebUI / Cherry Studio / IDE"]
        SSH["OpenSSH Local Port Forward<br/>127.0.0.1:11434 -> 遠端 11434<br/>Ed25519 免密專鑰 + 25s 心跳"]
        Bridge["colab_ssh_bridge.py<br/>Tornado 單執行緒非同步橋接器<br/>斷線 3s 自動重連"]
        Client -->|"HTTP (Ollama / OpenAI v1)"| SSH
        SSH -->|"本機 Loopback TCP"| Bridge
    end

    subgraph Cloud["Google Colab 雲端執行階段"]
        Proxy["Colab Runtime Proxy<br/>驗證 OAuth Token 與公鑰"]
        SSHD["容器內 sshd (OpenSSH)"]
        Ollama["Ollama Server<br/>僅監聽 127.0.0.1:11434<br/>FlashAttn + q8_0 KV Cache"]
        GPU["NVIDIA GPU<br/>L4 24GB / A100 / G4 96GB"]
        Proxy --> SSHD
        SSHD -->|"解密轉發 localhost:11434"| Ollama
        Ollama --> GPU
    end

    Bridge <-->|"TLS WebSocket (wss://.../colab/ssh)<br/>內層為 SSH 加密封包"| Proxy
```

### 2. 資料流向拆解

```text
[本機客戶端]
   │  http://127.0.0.1:11434 (Ollama API / OpenAI /v1 API)
   ▼
[本機 OpenSSH Client (-N -L 127.0.0.1:11434:127.0.0.1:11434)]
   │  使用專用金鑰 ~/.ssh/id_ed25519_colab，SSH 加密
   ▼
[colab_ssh_bridge.py (本機隨機 TCP 埠 <-> Tornado Async WebSocket)]
   │  攜帶 Google OAuth 派發的 colab-runtime-proxy-token 與 X-Colab-Ssh-Pubkey
   ▼  (TLS 加密直連 Google Colab Runtime Proxy)
[Colab VM 內建 sshd]
   │  解密並轉發至容器內 127.0.0.1:11434（不綁定 0.0.0.0）
   ▼
[Ollama Server] ──► [NVIDIA GPU (L4 / A100 / G4 / H100)]
```

### 3. 為什麼 Windows 需要 `colab_ssh_bridge.py`？
`google-colab-cli` 官方原生針對 Linux / macOS 開發。在 Windows 上直接執行 `colab ssh` 作為 OpenSSH `ProxyCommand` 時，會遇到三個底層問題：
1. Windows stdio 預設文字模式會轉換換行與 EOF 位元組，損毀 SSH 二進位封包。
2. `websocket-client` 在雙執行緒同時 `recv` / `send` Windows SSL Socket 時會於 SSH KEX 階段發生阻塞。
3. 若本機預設 `~/.ssh/id_ed25519` 設有 passphrase，背景無互動通道會卡在密碼提示。

`colab_ssh_bridge.py` 改用 `google-colab-cli` 虛擬環境內建的 **Tornado 單執行緒非同步事件迴圈** 建立本機純 TCP 迴路伺服器，並自動產生獨立的免密碼 Colab 專用金鑰 `~/.ssh/id_ed25519_colab`，完全避開上述問題且不需要額外安裝任何 Python 套件。

---

## 二、系統限制與注意事項（重要）

使用本架構前，請務必了解以下各項限制：

### 1. 硬體與 VRAM 限制
- **`gemma4:31b`（Q4_K_M）權重約 20 GB**，各 GPU 實際表現如下：
  | GPU | 可用 VRAM | `gemma4:31b` 運行狀態 | 建議 Context 上限 | 持續生成速度估算 |
  | :--- | :--- | :--- | :--- | :--- |
  | **L4（Pro）** | 24 GB（~22.5 GiB） | **100% GPU**（實測佔 21.0 GiB） | **8K**（需開 FlashAttn + `q8_0` KV + 單路並行） | ~14 – 16 tok/s（短句突發 23–30 tok/s） |
  | **A100（Pro/Pro+）** | 40 GB / 80 GB | 100% GPU，餘裕充足 | 32K – 64K | ~55 – 75 tok/s |
  | **G4（RTX PRO 6000）** | 96 GB | 100% GPU，可長 Context 或多併發 | 64K+ | ~55 – 75 tok/s（單路） |
- 若在 **24GB L4** 上把 `OLLAMA_CONTEXT_LENGTH` 開超過 8K 或提高 `OLLAMA_NUM_PARALLEL`，KV Cache 會撐爆 VRAM 導致溢位至 CPU 或 OOM。
- 欲執行 **70B 級以上模型**（權重 40GB+），必須使用 **A100（80GB）** 或 **G4（96GB）**。

### 2. Colab 方案、配額與計費限制
- **按開機時數計費，非按 Token 計費**：
  - 只要 Colab VM 還在運作，即使完全沒有發送推論請求，Compute Units 仍會持續扣除。
  - **關閉本機通道（Ctrl+C）不會停止雲端 VM**，用完務必執行 `stop_colab.ps1` 或 `colab stop -s <session>` 釋放機器。
- **付費方案月度估算（以 `gemma4:31b` Output Token 計）**：
  | 方案 | 月費 / 額度 | 建議 GPU | 每小時耗率 | 每月可開時長 | 滿載連續上限 | 日常互動量（20% 佔空比） |
  | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
  | **Colab Pro** | \$9.99 / 100 CU | **L4 24GB** | **2.73 CU/hr**（實測） | **~36.6 hr** | ~185萬 – 210萬 | ~37萬 – 42萬 |
  | **Colab Pro** | \$9.99 / 100 CU | G4 / A100 | ~10 – 12 CU/hr | ~8 – 10 hr | ~165萬 – 270萬 | ~33萬 – 54萬 |
  | **Colab Pro+** | \$49.99 / 600 CU | **L4 24GB** | **2.73 CU/hr**（實測） | **~220 hr** | ~1,110萬 – 1,265萬 | ~220萬 – 250萬 |
  | **Colab Pro+** | \$49.99 / 600 CU | G4 / A100 | ~10 – 12 CU/hr | ~50 – 60 hr | ~990萬 – 1,620萬 | ~200萬 – 325萬 |
  *(Compute Units 依 Google 官方規則於發放後 90 天到期；GPU 耗率由 Google 動態調整，可用 `colab usage` 查看即時費率。)*
- **尖峰時段機房滿載**：高階卡（`A100` / `G4` / `H100`）受帳號方案與區域容量影響，尖峰時段可能回傳 `HTTP 503` 無法配發，需改用 `L4` 或離峰重試。

### 3. 平台與網路架構限制
- **暫存環境（Ephemeral VM）**：Colab 關機後 VM 磁碟會重置，已下載的模型會清空，下次開機需重新 `ollama pull`（Colab 機房頻寬高，拉 20GB 模型通常僅約 1 分鐘）。
- **連線時長與閒置回收**：付費版仍受 Colab 連線生命週期管制（Pro+ 支援最長 24 小時背景執行）。
- **SSH 併發上限**：單一 Colab Runtime 同時允許的 SSH 連線數有限（通常上限 5 條）；若異常斷線殘留導致 `HTTP 429`，需清理舊連線或重啟 Session。
- **預設僅限本機存取**：通道預設綁定 `127.0.0.1`，僅供同一台電腦使用。若要分享給同區網裝置，可加 `-Bind 0.0.0.0`，但 Ollama / vLLM 沒有密碼，**同網段任何人都能直接使用你的 GPU 和點數**，只在信任的網路使用。
- **SSH 主機身分未驗證**：Colab VM 每次都是新的，所以連線時關閉了主機金鑰檢查，信任基礎是 Google 的 TLS 連線。
- **非官方保證相容**：`google-colab-cli` 上游目前宣告僅正式支援 Linux / macOS，若未來 Google 調整 `/colab/ssh` WebSocket 協定或 CLI 內部函式，本橋接器可能需要同步更新。本專案使用 CLI 內部函式，因此安裝指令鎖定已確認介面相容的 `0.8.1`。

### 4. 模型行為與合規提醒
- **Gemma 4 思考模式（Thinking Tokens）**：`gemma4:31b` 預設先輸出內部推理再產生最終答案，呼叫 OpenAI `/v1/chat/completions` 時建議設定 `max_tokens >= 1024`，否則可能因推理耗盡配額導致回傳空字串；簡單任務可改用 Ollama `/api/chat` 並傳入 `"think": false`。
- **必須有付費運算單元**：本專案走 SSH 通道，而 [Colab FAQ](https://research.google.com/colaboratory/faq.html) 規定，沒有付費運算單元（Compute Units）餘額時不能用 SSH 等遠端控制，執行階段可能被直接終止。請先確認餘額大於 0 再使用，免費帳號請勿使用本專案。
- **服務條款**：請遵守 [Google Colab Terms of Service](https://research.google.com/colaboratory/tos_v6.html)，僅作個人開發與研究使用，不要拿來對外提供服務。

---

## 三、檔案結構

| 檔案 | 說明 |
| :--- | :--- |
| `AGENTS.md` | 通用 Coding Agent 全自動操作手冊（明確規範「人只負責登入」） |
| `CLAUDE.md` | Claude Code 專用入口檔案（對應 `AGENTS.md`） |
| `.agents/skills/colab-gpu-bridge/SKILL.md` | 標準 Agent Skill 定義檔，供支援 Skills 的 Coding Agent 自動探索載入 |
| `agent_bootstrap.py` | 零外部依賴跨平台（Windows/macOS/Linux）自動化調度 CLI（支援 `--backend ollama` 與 `--backend vllm`） |
| `colab_ssh_bridge.py` | 本機非同步 Tornado TCP ↔ Colab SSH WebSocket 橋接與 Port Forward 主程式（含自動產生專鑰與斷線重連） |
| `setup_ollama.py` | 遠端 Colab Ollama 自動化部署腳本（依 VRAM 調校參數、串流顯示模型下載進度） |
| `setup_vllm.py` | 遠端 Colab vLLM 自動化部署腳本（預設 `Muse-Glimmer-1.5-30B`，自動依 GPU 架構選 NVFP4 + DFlash-2 / BF16 / Marlin 4-bit，開啟 `muse_glimmer` Tool & Reasoning Parser） |
| `start_colab.ps1` | Windows 一鍵 Ollama 全流程啟動腳本（`A100 -> G4 -> L4` + `11434` 通道） |
| `start_vllm.ps1` | Windows 一鍵 vLLM（Coding LLM）全流程啟動腳本（`G4 -> A100 -> L4` + `8000` 通道） |
| `start_tunnel.ps1` | Windows 獨立啟動／重啟本機加密通道（支援自訂 `-LocalPort`、`-RemotePort`、`-Bind`） |
| `stop_colab.ps1` | Windows 一鍵關閉遠端 Colab VM 並檢查剩餘點數（停止計費） |
| `LICENSE` | Apache License 2.0 授權條款全文 |

---

## 四、快速開始

以下以 Windows 為例，macOS / Linux 的指令在本章第 8 節。

### 1. 前置需求
- 已用 Git 下載本專案：先 `git clone https://github.com/chaworld/colab-gpu-ollama-bridge`，再 `cd colab-gpu-ollama-bridge`
- 本機已安裝 [uv](https://docs.astral.sh/uv/)、Windows 內建 OpenSSH (`ssh` / `ssh-keygen`)
- 擁有 Google Colab 帳號，且**付費運算單元（Compute Units）餘額大於 0**（例如 Colab Pro / Pro+），才能使用 SSH 通道與 L4 / A100 / G4
- （選用）本機已安裝 [Ollama CLI](https://ollama.com/) 以便直接用 `ollama run`

### 2. 安裝官方 `google-colab-cli` 並登入一次
```powershell
uv tool install google-colab-cli==0.8.1
uv tool update-shell
# 重新開啟終端機後執行一次 OAuth 登入（憑證會加密存於本機 Keyring）
colab whoami
```

### 3. 一鍵開機、部署並接出算力
```powershell
# 若 PowerShell 顯示「因為這個系統上已停用指令碼執行」，先執行這行（只影響目前視窗）
Set-ExecutionPolicy -Scope Process Bypass

# 預設自動嘗試 A100 -> G4 -> L4，部署 gemma4:31b 並轉發到 http://127.0.0.1:11434
.\start_colab.ps1

# 或指定只開 L4（最省點數）與其他模型
.\start_colab.ps1 -GpuPreference L4 -Model qwen3:32b
```

### 4. 驗證與使用
通道會佔住目前的視窗，請保持開著，**另開一個終端機**操作。此時本機 `http://127.0.0.1:11434` 就是雲端 Colab GPU 上的 Ollama：
```powershell
# 查看遠端模型與 GPU 載入比例（應顯示 100% GPU）
ollama ps

# 直接在終端機對話
ollama run gemma4:31b --verbose

# 隨時拉取並切換其他模型（直接下載至 Colab 236GB 硬碟）
ollama pull gemma4:26b
ollama run gemma4:26b
```

Python OpenAI SDK 範例：
```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:11434/v1", api_key="ollama")
resp = client.chat.completions.create(
    model="gemma4:31b",
    messages=[{"role": "user", "content": "用繁體中文簡短介紹你自己"}],
    max_tokens=1024,
)
print(resp.choices[0].message.content)
```

### 5. 部署 Coding LLM（vLLM 滿血版，支援 `Muse-Glimmer-1.5-30B`）
若要啟用原生 Tool Calling Parser、Reasoning Parser、長 Context 與 Blackwell NVFP4 + DFlash-2 加速，請使用 **vLLM 後端**（自動建立獨立 `/opt/vllm-venv` 安裝 `vllm` 正式版（0.36.0 以上）避免套件衝突）：

```powershell
# 一鍵啟動（優先嘗試 G4 96GB Blackwell -> A100 -> L4，並將 8000 埠加密轉回本機）
.\start_vllm.ps1

# 或使用跨平台 agent_bootstrap.py
uv run --no-project python agent_bootstrap.py provision -s muse --backend vllm --gpus G4,A100,L4 --served-name muse-glimmer-1.5
uv run --no-project python agent_bootstrap.py tunnel -s muse --local-port 8000 --remote-port 8000
# 通道保持開著，另開一個終端機驗證
uv run --no-project python agent_bootstrap.py verify --backend vllm --local-port 8000 --model muse-glimmer-1.5
```

- **自動硬體適配**：
  - **G4（96GB Blackwell）**：自動載入 `meta-models/Muse-Glimmer-1.5-30B-NVFP4`（17.4 GB）+ `DFlash-2` 加速草稿模型，開 **128K Context**。
  - **A100 80GB**：自動載入全精度 BF16（`meta-models/Muse-Glimmer-1.5-30B`，59.6 GB），開 **64K Context**。
  - **A100 40GB / L4 24GB**：自動以 vLLM Marlin W4A16 載入 `NVFP4`（17.4 GB），開 **32K / 16K Context**。
- **接入 Coding Agent（Cline / Roo Code / Continue / OpenAI SDK）**：Base URL 填 `http://127.0.0.1:8000/v1`、Model 填 `muse-glimmer-1.5`。

### 6. 轉發其他服務（ComfyUI / Gradio / 自訂 API）
```powershell
# 範例：將 Colab 遠端 8188 (ComfyUI) 或 7860 (Gradio) 接回本機
.\start_tunnel.ps1 -LocalPort 8188 -RemotePort 8188
```

### 7. 用完務必關機停扣點
```powershell
.\stop_colab.ps1              # 關閉預設 gemma4 session
.\stop_colab.ps1 -Session muse # 關閉 vLLM muse session
```

部署失敗時，腳本會自動關閉剛開的 VM；要保留除錯，請用 `agent_bootstrap.py provision --keep-on-failure`（會繼續扣點）。

### 8. macOS / Linux
安裝與登入和上面第 1、2 節相同，接著執行：
```bash
# 開 GPU 並部署 gemma4:31b（只想開 L4 就改成 --gpus L4）
uv run --no-project python agent_bootstrap.py provision -s gemma4 --gpus A100,G4,L4 --model gemma4:31b

# 建立通道，這個視窗保持開著
uv run --no-project python agent_bootstrap.py tunnel -s gemma4

# 另開一個終端機，驗證推論
uv run --no-project python agent_bootstrap.py verify --model gemma4:31b

# 用完關機，停止扣點
uv run --no-project python agent_bootstrap.py stop -s gemma4
```
沒有系統 Keyring 的 Linux（例如沒有桌面環境的主機）存不了登入憑證，`colab` 每次執行都會要求重新登入。

---

## 五、常見問題（FAQ）

- **Q：本機 `11434` 埠已經被本機 Ollama 佔用怎麼辦？**
  啟動通道時改用其他本機埠即可，例如 `.\start_tunnel.ps1 -LocalPort 11435 -RemotePort 11434`，呼叫時改連 `http://127.0.0.1:11435`（或設定 `$env:OLLAMA_HOST="http://127.0.0.1:11435"`）。
- **Q：遇到 `HTTP 429`（SSH session limit reached）怎麼辦？**
  代表遠端殘留舊 SSH 連線，先關掉多餘的通道視窗再重連；仍然不行就執行 `colab stop -s gemma4` 關掉主機，再重新部署。
- **Q：怎麼確認目前還在不在扣點？**
  執行 `colab usage` 與 `colab sessions`，確認 `Active assignments: 0` 且 `Usage rate: 0.00/hr` 即代表已完全停止計費。

---

## 六、授權

Copyright 2026 chaworld。本專案採用 [Apache License 2.0](./LICENSE)。本專案不是 Google 官方產品；`google-colab-cli`、Ollama、vLLM 與各模型依其各自的授權條款。
