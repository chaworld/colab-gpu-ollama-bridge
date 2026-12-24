"""Install vLLM nightly in an isolated uv venv on Colab and serve a Coding LLM (default: Muse Glimmer 1.5 30B).

Environment overrides (pass via `colab exec --env KEY=VAL`):
  - VLLM_MODEL             (default: auto-selected by GPU arch/VRAM for Muse-Glimmer-1.5-30B)
  - VLLM_SERVED_NAME       (default: muse-glimmer-1.5)
  - VLLM_MAX_MODEL_LEN     (default: auto by VRAM: 131072 / 65536 / 32768 / 16384)
  - VLLM_PORT              (default: 8000)
  - VLLM_ENABLE_DFLASH     (default: 1 on Blackwell >= 90GB, else 0)
  - VLLM_KV_CACHE_DTYPE    (default: auto)
  - VLLM_GPU_MEM_UTIL      (default: 0.90)
  - VLLM_TOOL_PARSER       (default: muse_glimmer for Muse-Glimmer models, else empty)
  - VLLM_REASONING_PARSER  (default: muse_glimmer for Muse-Glimmer models, else empty)
  - VLLM_NIGHTLY           (default: 1 — required for Muse Glimmer 1.5 PR #75696 until v0.36 stable)
  - HF_TOKEN               (optional, only needed for gated Hugging Face repos)
"""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request


def run_stream(cmd: str, env=None, check: bool = True):
    print(f">>> {cmd}", flush=True)
    proc = subprocess.Popen(
        cmd,
        shell=True,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    last_emit = time.time()
    buf_lines = []
    assert proc.stdout is not None
    for line in proc.stdout:
        buf_lines.append(line.rstrip())
        now = time.time()
        # Keep stdout active every few seconds so `colab exec` never times out
        if now - last_emit >= 2.0 or "error" in line.lower() or "installed" in line.lower() or "downloading" in line.lower():
            for l in buf_lines[-8:]:
                print(l, flush=True)
            buf_lines.clear()
            last_emit = now
    for l in buf_lines[-10:]:
        print(l, flush=True)
    rc = proc.wait()
    if check and rc != 0:
        raise subprocess.CalledProcessError(rc, cmd)
    return rc


def detect_gpu():
    out = subprocess.check_output(
        "nvidia-smi --query-gpu=name,memory.total,compute_cap --format=csv,noheader,nounits",
        shell=True,
        text=True,
    ).strip().splitlines()[0]
    parts = [p.strip() for p in out.split(",")]
    name = parts[0]
    vram_mb = int(float(parts[1]))
    cc = float(parts[2])
    return name, vram_mb, cc


gpu_name, vram_mb, cc = detect_gpu()
print(f">>> Detected GPU: {gpu_name} | VRAM: {vram_mb} MiB | Compute Cap: {cc}", flush=True)

is_blackwell = cc >= 10.0
user_model = os.environ.get("VLLM_MODEL", "").strip()
served_name = os.environ.get("VLLM_SERVED_NAME", "muse-glimmer-1.5").strip()
port = int(os.environ.get("VLLM_PORT", "8000"))
kv_dtype = os.environ.get("VLLM_KV_CACHE_DTYPE", "auto").strip()
gpu_mem_util = os.environ.get("VLLM_GPU_MEM_UTIL", "").strip()
use_nightly = os.environ.get("VLLM_NIGHTLY", "1").strip() == "1"

# Auto-pick best checkpoint and safe limits for this GPU
enforce_eager = False
default_dflash = "0"
drafter_model = None

if user_model:
    model_id = user_model
    if vram_mb >= 75000:
        default_ctx, default_util = "131072", "0.90"
    elif vram_mb >= 36000:
        default_ctx, default_util = "32768", "0.92"
    else:
        default_ctx, default_util = "16384", "0.92"
        enforce_eager = True
else:
    if is_blackwell and vram_mb >= 36000:
        model_id = "meta-models/Muse-Glimmer-1.5-30B-NVFP4"
        drafter_model = "meta-models/Muse-Glimmer-1.5-30B-NVFP4-assistant"
        default_ctx, default_util = ("131072", "0.90") if vram_mb >= 75000 else ("32768", "0.90")
        default_dflash = "1" if vram_mb >= 75000 else "0"
    elif vram_mb >= 75000:
        # A100 80GB / H100 80GB: BF16 59.6GB fits cleanly with zero quantization kernel risks
        model_id = "meta-models/Muse-Glimmer-1.5-30B"
        default_ctx, default_util = "65536", "0.92"
    elif vram_mb >= 36000:
        # A100 40GB: use NVFP4 checkpoint (~17.4 GB) via vLLM Marlin fallback
        model_id = "meta-models/Muse-Glimmer-1.5-30B-NVFP4"
        default_ctx, default_util = "32768", "0.92"
    elif vram_mb >= 20000:
        # L4 24GB: use NVFP4 checkpoint (~17.4 GB) with conservative context & eager mode
        model_id = "meta-models/Muse-Glimmer-1.5-30B-NVFP4"
        default_ctx, default_util = "16384", "0.92"
        enforce_eager = True
    else:
        raise RuntimeError(
            f"GPU VRAM ({vram_mb} MiB) is too small for Muse-Glimmer-1.5-30B in vLLM. "
            "Use L4 (24GB), A100 (40/80GB), or G4 (96GB Blackwell)."
        )

max_model_len = os.environ.get("VLLM_MAX_MODEL_LEN", default_ctx).strip()
gpu_mem_util = gpu_mem_util or default_util
enable_dflash = os.environ.get("VLLM_ENABLE_DFLASH", default_dflash).strip() == "1"

is_muse = "muse-glimmer" in model_id.lower() or "muse_glimmer" in model_id.lower()
tool_parser = os.environ.get("VLLM_TOOL_PARSER", "muse_glimmer" if is_muse else "").strip()
reasoning_parser = os.environ.get("VLLM_REASONING_PARSER", "muse_glimmer" if is_muse else "").strip()

print(
    f">>> Plan: model={model_id} | served={served_name} | max_len={max_model_len} | "
    f"mem_util={gpu_mem_util} | dflash={enable_dflash} | eager={enforce_eager}",
    flush=True,
)

# 1. Ensure uv is installed for fast isolated venv setup
if not shutil.which("uv"):
    run_stream("curl -LsSf https://astral.sh/uv/install.sh | sh")
uv_bin = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")

venv_dir = "/opt/vllm-venv"
vllm_bin = f"{venv_dir}/bin/vllm"
venv_py = f"{venv_dir}/bin/python"

if not os.path.exists(vllm_bin):
    run_stream(f"{uv_bin} venv {venv_dir} --python 3.12")
    if use_nightly:
        run_stream(
            f"{uv_bin} pip install --python {venv_py} --pre "
            "--extra-index-url https://wheels.vllm.ai/nightly "
            "--index-strategy unsafe-best-match "
            "vllm hf_transfer"
        )
    else:
        run_stream(f"{uv_bin} pip install --python {venv_py} vllm hf_transfer")

# Print installed vLLM & torch versions
run_stream(
    f'{venv_py} -c "import torch, vllm; print(\'vllm=\', vllm.__version__, \'torch=\', torch.__version__, \'cuda=\', torch.version.cuda)"'
)

# 2. Stop any existing vLLM / Ollama processes to free GPU VRAM
subprocess.run("pkill -f 'vllm serve' || true; pkill -f 'ollama serve' || true", shell=True)
time.sleep(2)

# 3. Build `vllm serve` command
cmd = [
    vllm_bin,
    "serve",
    model_id,
    "--host", "127.0.0.1",
    "--port", str(port),
    "--served-model-name", served_name,
    "--tensor-parallel-size", "1",
    "--max-model-len", max_model_len,
    "--gpu-memory-utilization", gpu_mem_util,
    "--kv-cache-dtype", kv_dtype,
    "--generation-config", "auto",
]
if tool_parser:
    cmd += ["--enable-auto-tool-choice", "--tool-call-parser", tool_parser]
if reasoning_parser:
    cmd += ["--reasoning-parser", reasoning_parser]
if enforce_eager:
    cmd += ["--enforce-eager"]
if enable_dflash and drafter_model:
    spec_cfg = json.dumps({
        "method": "dflash",
        "model": drafter_model,
        "num_speculative_tokens": 15,
    })
    cmd += ["--speculative-config", spec_cfg]

env = os.environ.copy()
env["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
env["VLLM_USAGE_STATS_DISABLED"] = "1"

log_path = "/tmp/vllm.log"
print(">>> Launching:", " ".join(cmd), flush=True)
log_file = open(log_path, "w")
proc = subprocess.Popen(
    cmd,
    env=env,
    stdout=log_file,
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
print(f">>> Started vLLM server (PID {proc.pid}), waiting for http://127.0.0.1:{port}/health ...", flush=True)

# 4. Stream progress from /tmp/vllm.log until /health responds 200
last_pos = 0
last_heartbeat = time.time()
deadline = time.time() + 1200  # up to 20 min for large download + first load

while time.time() < deadline:
    # Check if server crashed
    rc = proc.poll()
    if rc is not None:
        log_file.flush()
        with open(log_path, "r", errors="replace") as f:
            tail = f.read()[-4000:]
        print(f"[ERROR] vLLM exited early with code {rc}. Last logs:\n{tail}", flush=True)
        sys.exit(rc or 1)

    # Check health endpoint
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
            if r.status == 200:
                print(f">>> vLLM HEALTHY on http://127.0.0.1:{port}!", flush=True)
                break
    except Exception:
        pass

    # Print new log lines periodically so colab exec never times out
    try:
        with open(log_path, "r", errors="replace") as f:
            f.seek(last_pos)
            chunk = f.read()
            last_pos = f.tell()
        if chunk.strip():
            lines = [ln for ln in chunk.splitlines() if ln.strip()]
            for ln in lines[-4:]:
                print(f"[vllm] {ln[:220]}", flush=True)
            last_heartbeat = time.time()
        elif time.time() - last_heartbeat >= 10:
            print("[vllm] still loading / downloading weights...", flush=True)
            last_heartbeat = time.time()
    except Exception:
        pass

    time.sleep(3)
else:
    raise RuntimeError("vLLM did not become healthy within 20 minutes.")

# 5. Show /v1/models and GPU VRAM usage
with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=10) as r:
    print(">>> /v1/models:", r.read().decode(), flush=True)
print(subprocess.check_output("nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv", shell=True, text=True), flush=True)
