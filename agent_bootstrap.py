#!/usr/bin/env python3
"""Cross-platform (Windows/macOS/Linux) helper CLI for Coding Agents.

Uses ONLY Python standard library so any agent can run `check`, `provision`,
`tunnel`, `verify`, and `stop` cleanly without shell-quoting headaches.
"""

import argparse
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

REPO_DIR = Path(__file__).resolve().parent


def find_colab_exe() -> Optional[str]:
    found = shutil.which("colab")
    if found:
        return found
    home = Path.home()
    candidates = [
        home / ".local" / "bin" / ("colab.exe" if os.name == "nt" else "colab"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def find_colab_venv_python() -> Optional[str]:
    candidates = []
    uv_exe = shutil.which("uv")
    if uv_exe:
        try:
            tool_dir = subprocess.check_output(
                [uv_exe, "tool", "dir"], text=True, stderr=subprocess.DEVNULL
            ).strip()
            if tool_dir:
                td = Path(tool_dir) / "google-colab-cli"
                candidates.append(td / "Scripts" / "python.exe")
                candidates.append(td / "bin" / "python")
        except Exception:
            pass

    home = Path.home()
    if os.name == "nt":
        for env_key in ("APPDATA", "LOCALAPPDATA"):
            base = os.environ.get(env_key)
            if base:
                candidates.append(Path(base) / "uv" / "tools" / "google-colab-cli" / "Scripts" / "python.exe")
    else:
        candidates.append(home / ".local" / "share" / "uv" / "tools" / "google-colab-cli" / "bin" / "python")

    for p in candidates:
        if p.exists():
            return str(p)
    return None


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def pick_local_port(preferred: int = 11434) -> int:
    for port in (preferred, 11435, 11436, 11437, 11438):
        if not is_port_in_use(port):
            return port
    return preferred


def check_colab_auth_without_prompt(colab_exe: str) -> dict:
    """Check whether colab CLI already has valid cached credentials without blocking on OAuth stdin."""
    try:
        proc = subprocess.run(
            [colab_exe, "whoami"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode == 0 and "Auth provider:" in out:
            return {"authenticated": True, "detail": out.strip()}
        return {"authenticated": False, "detail": out.strip()[:400]}
    except subprocess.TimeoutExpired:
        return {"authenticated": False, "detail": "Timed out (waiting for OAuth login)"}
    except Exception as e:
        return {"authenticated": False, "detail": str(e)}


def cmd_check(_args: argparse.Namespace) -> int:
    colab_exe = find_colab_exe()
    colab_py = find_colab_venv_python()
    port_11434_busy = is_port_in_use(11434)
    recommended_port = 11434 if not port_11434_busy else pick_local_port(11435)

    # If 11434 is listening, check if it's already an Ollama endpoint
    ollama_on_11434 = None
    if port_11434_busy:
        try:
            with urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=2) as r:
                ollama_on_11434 = json.loads(r.read().decode("utf-8"))
        except Exception:
            ollama_on_11434 = {"reachable": False}

    auth_info = {"authenticated": False, "detail": "colab CLI not installed"}
    usage_text = None
    sessions_text = None
    if colab_exe:
        auth_info = check_colab_auth_without_prompt(colab_exe)
        if auth_info["authenticated"]:
            try:
                usage_text = subprocess.check_output(
                    [colab_exe, "usage"], text=True, stderr=subprocess.STDOUT, timeout=20
                ).strip()
            except Exception as e:
                usage_text = f"error: {e}"
            try:
                sessions_text = subprocess.check_output(
                    [colab_exe, "sessions"], text=True, stderr=subprocess.STDOUT, timeout=20
                ).strip()
            except Exception as e:
                sessions_text = f"error: {e}"

    report = {
        "os": platform.system(),
        "python": sys.executable,
        "uv": shutil.which("uv"),
        "ssh": shutil.which("ssh"),
        "ssh_keygen": shutil.which("ssh-keygen"),
        "ollama_cli": shutil.which("ollama"),
        "colab_exe": colab_exe,
        "colab_venv_python": colab_py,
        "authenticated": auth_info["authenticated"],
        "auth_detail": auth_info["detail"] if auth_info["authenticated"] else "LOGIN_REQUIRED",
        "port_11434_in_use": port_11434_busy,
        "ollama_on_11434": ollama_on_11434,
        "recommended_local_port": recommended_port,
        "usage": usage_text,
        "sessions": sessions_text,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def has_paid_units(colab_exe: Optional[str]) -> bool:
    """Colab only allows SSH remote control with a positive paid compute-unit balance."""
    if not colab_exe:
        print("[ERROR] colab CLI not found. Run: uv tool install google-colab-cli==0.8.1", file=sys.stderr)
        return False
    try:
        res = subprocess.run([colab_exe, "usage"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        found = re.search(r"Current balance:\s*(-?[\d.]+)", res.stdout or "")
    except (OSError, subprocess.TimeoutExpired):
        found = None
    if not found:
        print("[ERROR] Could not read the compute-unit balance. Run `colab usage`, then retry.", file=sys.stderr)
        return False
    if float(found.group(1)) <= 0:
        print("[ERROR] No paid Colab compute units: the Colab FAQ disallows SSH without them.", file=sys.stderr)
        return False
    return True


def cmd_provision(args: argparse.Namespace) -> int:
    colab_exe = find_colab_exe()
    if not has_paid_units(colab_exe):
        return 1

    gpu_list = [g.strip().upper() for g in args.gpus.split(",") if g.strip()]
    chosen_gpu = None

    if not args.reuse_existing:
        for gpu in gpu_list:
            print(f">>> Trying Colab GPU: {gpu} (session: {args.session})...", flush=True)
            res = subprocess.run([colab_exe, "new", "-s", args.session, "--gpu", gpu])
            if res.returncode == 0:
                chosen_gpu = gpu
                print(f">>> Provisioned GPU: {gpu}", flush=True)
                break
            print(f">>> GPU {gpu} unavailable (exit {res.returncode}), trying next...", flush=True)
        if not chosen_gpu:
            print(f"[ERROR] Failed to provision any GPU from: {gpu_list}", file=sys.stderr)
            return 1

    subprocess.run([colab_exe, "usage"], check=False)

    if args.backend == "vllm":
        setup_script = str(REPO_DIR / "setup_vllm.py")
        cmd = [
            colab_exe,
            "exec",
            "-s", args.session,
            "--timeout", str(max(args.timeout, 600)),
            "--env", f"VLLM_SERVED_NAME={args.served_name}",
            "--env", f"VLLM_PORT={args.remote_port}",
        ]
        if args.model:
            cmd += ["--env", f"VLLM_MODEL={args.model}"]
        if args.num_ctx:
            cmd += ["--env", f"VLLM_MAX_MODEL_LEN={args.num_ctx}"]
        cmd += ["-f", setup_script]
        print(f">>> Running remote vLLM setup (served_name='{args.served_name}')...", flush=True)
    else:
        setup_script = str(REPO_DIR / "setup_ollama.py")
        model_name = args.model or "gemma4:31b"
        cmd = [
            colab_exe,
            "exec",
            "-s", args.session,
            "--timeout", str(args.timeout),
            "--env", f"OLLAMA_MODEL={model_name}",
        ]
        if args.num_ctx:
            cmd += ["--env", f"OLLAMA_CONTEXT_LENGTH={args.num_ctx}"]
        cmd += ["-f", setup_script]
        print(f">>> Running remote Ollama setup for model '{model_name}'...", flush=True)

    rc = 1
    try:
        rc = subprocess.run(cmd).returncode
    finally:
        # A failed or interrupted setup must not leave a new VM billing in the background.
        if rc != 0 and chosen_gpu and not args.keep_on_failure:
            print(f">>> Setup failed; stopping session '{args.session}' to stop billing...", flush=True)
            if subprocess.call([colab_exe, "stop", "-s", args.session]) != 0:
                print(f"[WARN] Stop failed. STILL BILLING: run `colab stop -s {args.session}`", file=sys.stderr)
        elif rc != 0:
            print(f"[WARN] Session '{args.session}' is still running and billing.", file=sys.stderr)
    return rc


def cmd_tunnel(args: argparse.Namespace) -> int:
    colab_py = find_colab_venv_python()
    if not colab_py:
        print("[ERROR] google-colab-cli Python venv not found. Run: uv tool install google-colab-cli==0.8.1", file=sys.stderr)
        return 1
    if not has_paid_units(find_colab_exe()):
        return 1

    bridge_script = str(REPO_DIR / "colab_ssh_bridge.py")
    cmd = [
        colab_py,
        bridge_script,
        "-s", args.session,
        "--bind", args.bind,
        "--local-port", str(args.local_port),
        "--remote-port", str(args.remote_port),
    ]
    if args.identity:
        cmd += ["-i", args.identity]
    if args.verbose:
        cmd += ["-v"]
    proc = subprocess.Popen(cmd)
    # Pass a kill on, so stopping this process never leaves the tunnel running.
    signal.signal(signal.SIGTERM, lambda *_: proc.terminate())
    try:
        return proc.wait()
    except KeyboardInterrupt:
        return proc.wait()


def cmd_verify(args: argparse.Namespace) -> int:
    base = f"http://127.0.0.1:{args.local_port}"
    result = {
        "backend": args.backend,
        "base_url": base,
        "openai_base_url": f"{base}/v1",
        "model": args.model,
    }

    if args.backend == "vllm":
        with urllib.request.urlopen(f"{base}/v1/models", timeout=15) as r:
            models_resp = json.loads(r.read().decode("utf-8"))
            result["installed_models"] = [m["id"] for m in models_resp.get("data", [])]
        model_to_call = args.model or (result["installed_models"][0] if result["installed_models"] else "muse-glimmer-1.5")
        result["model"] = model_to_call

        payload = {
            "model": model_to_call,
            "messages": [{"role": "user", "content": "Write a 1-line Python function `add(a, b)` returning `a + b`. Keep it concise."}],
            "max_tokens": 512,
            "temperature": 0.2,
        }
        req = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=600) as r:
            chat = json.loads(r.read().decode("utf-8"))
        dt = time.time() - t0
        usage = chat.get("usage", {})
        comp_toks = usage.get("completion_tokens", 0)
        msg = chat.get("choices", [{}])[0].get("message", {})
        result["elapsed_sec"] = round(dt, 2)
        result["prompt_tokens"] = usage.get("prompt_tokens")
        result["completion_tokens"] = comp_toks
        result["effective_tok_per_sec"] = round(comp_toks / dt, 1) if dt > 0 and comp_toks else None
        result["reply"] = (msg.get("content") or "").strip()
        if msg.get("reasoning") or msg.get("reasoning_content"):
            result["has_reasoning"] = True
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    # Ollama backend verification
    args.model = args.model or "gemma4:31b"
    result["model"] = args.model
    with urllib.request.urlopen(f"{base}/api/version", timeout=10) as r:
        result["ollama_version"] = json.loads(r.read().decode("utf-8")).get("version")
    with urllib.request.urlopen(f"{base}/api/tags", timeout=10) as r:
        tags = json.loads(r.read().decode("utf-8"))
        result["installed_models"] = [m["name"] for m in tags.get("models", [])]

    payload = {
        "model": args.model,
        "think": False,
        "stream": False,
        "messages": [{"role": "user", "content": "Reply with OK and your model family in one short sentence."}],
    }
    req = urllib.request.Request(
        f"{base}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        chat = json.loads(r.read().decode("utf-8"))
    dt = time.time() - t0
    eval_count = chat.get("eval_count", 0)
    eval_dur = chat.get("eval_duration", 0) / 1e9
    result["elapsed_sec"] = round(dt, 2)
    result["eval_tokens"] = eval_count
    result["tok_per_sec"] = round(eval_count / eval_dur, 1) if eval_dur > 0 else None
    result["reply"] = chat.get("message", {}).get("content", "").strip()

    with urllib.request.urlopen(f"{base}/api/ps", timeout=10) as r:
        ps = json.loads(r.read().decode("utf-8"))
        result["running_models"] = [
            {
                "name": m.get("name"),
                "size_bytes": m.get("size"),
                "size_vram_bytes": m.get("size_vram"),
                "context_length": m.get("context_length"),
                "runner": m.get("runner"),
            }
            for m in ps.get("models", [])
        ]

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    colab_exe = find_colab_exe()
    if not colab_exe:
        print("[ERROR] colab CLI not found.", file=sys.stderr)
        return 1
    rc = subprocess.call([colab_exe, "stop", "-s", args.session])
    subprocess.call([colab_exe, "usage"])
    return rc


def main() -> None:
    parser = argparse.ArgumentParser(description="Cross-platform Colab GPU bridge orchestrator for Coding Agents")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="Inspect environment, auth status, ports, sessions, and compute units (JSON)")

    p_prov = sub.add_parser("provision", help="Provision best GPU and deploy Ollama or vLLM on Colab")
    p_prov.add_argument("-s", "--session", default="gemma4")
    p_prov.add_argument("--backend", choices=["ollama", "vllm"], default="ollama")
    p_prov.add_argument("--gpus", default="A100,G4,L4", help="Comma-separated GPU fallback order")
    p_prov.add_argument("--model", default="", help="Model name/repo (defaults to gemma4:31b for ollama, auto Muse-Glimmer-1.5 for vllm)")
    p_prov.add_argument("--served-name", default="muse-glimmer-1.5", help="vLLM --served-model-name")
    p_prov.add_argument("--remote-port", type=int, default=8000, help="vLLM remote port (default 8000)")
    p_prov.add_argument("--num-ctx", default=None, help="Optional context length override")
    p_prov.add_argument("--timeout", type=int, default=300)
    p_prov.add_argument("--reuse-existing", action="store_true", help="Skip `colab new` and reuse existing session")
    p_prov.add_argument("--keep-on-failure", action="store_true", help="Keep a new VM running (and billing) if setup fails")

    p_tun = sub.add_parser("tunnel", help="Start encrypted Colab SSH port-forwarding tunnel")
    p_tun.add_argument("-s", "--session", default="gemma4")
    p_tun.add_argument("--bind", default="127.0.0.1")
    p_tun.add_argument("--local-port", type=int, default=11434)
    p_tun.add_argument("--remote-port", type=int, default=11434)
    p_tun.add_argument("-i", "--identity", default=None)
    p_tun.add_argument("-v", "--verbose", action="store_true")

    p_ver = sub.add_parser("verify", help="Verify live inference through local tunnel (JSON)")
    p_ver.add_argument("--backend", choices=["ollama", "vllm"], default="ollama")
    p_ver.add_argument("--local-port", type=int, default=11434)
    p_ver.add_argument("--model", default="", help="Defaults to gemma4:31b for ollama, first served model for vllm")

    p_stop = sub.add_parser("stop", help="Stop Colab VM session to halt compute-unit billing")
    p_stop.add_argument("-s", "--session", default="gemma4")

    args = parser.parse_args()
    handlers = {
        "check": cmd_check,
        "provision": cmd_provision,
        "tunnel": cmd_tunnel,
        "verify": cmd_verify,
        "stop": cmd_stop,
    }
    sys.exit(handlers[args.command](args))


if __name__ == "__main__":
    main()
