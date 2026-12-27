---
name: colab-gpu-bridge
description: Automatically provision a Google Colab GPU runtime, deploy Ollama (e.g. gemma4:31b or any model), and bridge it securely to localhost over official Colab SSH WebSocket with zero public exposure. Human only handles one-time Google OAuth login.
---

# Skill: Colab GPU Bridge (Zero-Touch Setup Except Login)

Follow the complete step-by-step playbook in [`AGENTS.md`](../../../AGENTS.md) at the repository root.

## Core Execution Loop
1. Run `python agent_bootstrap.py check` to inspect `uv`, `colab_exe`, OAuth auth state, port availability (`recommended_local_port`), active sessions, and compute units.
2. Install missing `uv` or `google-colab-cli` (`uv tool install google-colab-cli==0.8.1`) automatically.
3. **Human-only gate**: If `authenticated` is `false`, pause and ask the user to run `colab whoami` in their own terminal and log in there. The authorization code goes only into that terminal, never into the chat. Wait for the user to say they are done, then run `check` again. Never bypass or automate Google login.
4. Run `python agent_bootstrap.py provision -s <session> --backend <ollama|vllm> --gpus <G4,A100,L4> [--model <model>]` (check existing sessions first to avoid duplicate billing; stop if the account has no paid Compute Units, because the Colab FAQ disallows SSH remote control without them).
5. Launch persistent daemon `python agent_bootstrap.py tunnel -s <session> --local-port <port> --remote-port <11434|8000>` (uses Tornado async TCP<->WS bridge so Windows/macOS/Linux all work reliably).
6. Run `python agent_bootstrap.py verify --backend <ollama|vllm> --local-port <port> --model <model>` to verify live GPU inference and report the ready `http://127.0.0.1:<port>` & `/v1` endpoints.
7. When the user is done, run `python agent_bootstrap.py stop -s <session>` and terminate the background tunnel so compute-unit billing stops immediately.
