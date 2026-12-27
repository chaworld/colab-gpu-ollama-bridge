# CLAUDE.md

請完整閱讀並嚴格遵循本倉庫根目錄的 [`AGENTS.md`](./AGENTS.md)。

## 快速規則摘要
1. **人只負責登入**：由你自動執行 `python agent_bootstrap.py check`、安裝缺失的 `uv` / `google-colab-cli`、配發 GPU、部署 Ollama 與啟動加密通道；只有當 `authenticated` 為 `false` 時，才暫停，請使用者在自己的終端機執行 `colab whoami` 登入（授權碼只貼在那個終端機，不貼進對話），等使用者說完成後再跑一次 check。
2. **禁止直接用 `colab ssh` 當 Windows ProxyCommand**：一律使用 `python agent_bootstrap.py tunnel`（內部透過 `colab_ssh_bridge.py` 的 Tornado 非同步橋接器運作，支援 Windows/macOS/Linux 與自動重連）。
3. **驗證並提醒計費**：通道建立後務必跑 `python agent_bootstrap.py verify` 確認 100% GPU 與實際回覆，並在交付時提醒使用者用完呼叫 `python agent_bootstrap.py stop -s <session>` 停止計費。
