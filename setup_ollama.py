"""Install Ollama on a Colab GPU VM, apply VRAM-aware tuning, and pull the target model.

Environment overrides (pass via `colab exec --env KEY=VAL`):
  - OLLAMA_MODEL          (default: gemma4:31b)
  - OLLAMA_CONTEXT_LENGTH (default: auto by GPU VRAM: 65536 / 32768 / 8192 / 4096)
  - OLLAMA_KV_CACHE_TYPE  (default: q8_0)
  - OLLAMA_KEEP_ALIVE     (default: 24h)
"""

import json
import os
import subprocess
import time
import urllib.request


def run(cmd: str, check: bool = True):
    print(f">>> {cmd}", flush=True)
    return subprocess.run(cmd, shell=True, check=check)


def get_vram_mb() -> int:
    out = subprocess.check_output(
        "nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits", shell=True
    ).decode().strip().splitlines()[0]
    return int(out.strip())


model = os.environ.get("OLLAMA_MODEL", "gemma4:31b")
kv_cache_type = os.environ.get("OLLAMA_KV_CACHE_TYPE", "q8_0")
keep_alive = os.environ.get("OLLAMA_KEEP_ALIVE", "24h")

vram_mb = get_vram_mb()
print(f">>> Detected GPU VRAM: {vram_mb} MiB", flush=True)

# Pick safe default context length and parallelism based on GPU VRAM
if vram_mb >= 75000:
    default_ctx, default_parallel = "65536", "2"
elif vram_mb >= 38000:
    default_ctx, default_parallel = "32768", "2"
elif vram_mb >= 20000:
    default_ctx, default_parallel = "8192", "1"
else:
    default_ctx, default_parallel = "4096", "1"
    print(
        f"[WARN] VRAM ({vram_mb} MiB) is under 20 GiB; large models like gemma4:31b (~20 GB) "
        "will partially offload to CPU and run significantly slower.",
        flush=True,
    )

ctx_len = os.environ.get("OLLAMA_CONTEXT_LENGTH", default_ctx)
num_parallel = os.environ.get("OLLAMA_NUM_PARALLEL", default_parallel)

run("apt-get update -qq && apt-get install -y -qq --no-install-recommends curl ca-certificates zstd pciutils")
run("curl -fsSL https://ollama.com/install.sh | sh")
subprocess.run("pkill -f 'ollama serve' || true", shell=True)
time.sleep(1)

env = os.environ.copy()
env.update({
    "OLLAMA_HOST": "127.0.0.1:11434",
    "OLLAMA_FLASH_ATTENTION": "1",
    "OLLAMA_KV_CACHE_TYPE": kv_cache_type,
    "OLLAMA_CONTEXT_LENGTH": ctx_len,
    "OLLAMA_NUM_PARALLEL": num_parallel,
    "OLLAMA_MAX_LOADED_MODELS": "1",
    "OLLAMA_KEEP_ALIVE": keep_alive,
})

log_file = open("/tmp/ollama.log", "w")
proc = subprocess.Popen(
    ["ollama", "serve"],
    env=env,
    stdout=log_file,
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
print(
    f">>> Started ollama serve (PID {proc.pid}, model={model}, "
    f"num_ctx={ctx_len}, kv={kv_cache_type}, parallel={num_parallel})",
    flush=True,
)

for _ in range(30):
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=2) as r:
            print(">>> Ollama API ready:", r.read().decode(), flush=True)
            break
    except Exception:
        time.sleep(1)
else:
    raise RuntimeError("Ollama failed to start within 30s")

# Stream pull progress via HTTP so `colab exec` never hits its silence timeout
print(f">>> Pulling {model} ...", flush=True)
req = urllib.request.Request(
    "http://127.0.0.1:11434/api/pull",
    data=json.dumps({"name": model, "stream": True}).encode("utf-8"),
    headers={"Content-Type": "application/json"},
)
last_print = 0.0
with urllib.request.urlopen(req, timeout=1800) as r:
    for raw_line in r:
        msg = json.loads(raw_line.decode("utf-8"))
        now = time.time()
        status = msg.get("status", "")
        total = msg.get("total", 0)
        completed = msg.get("completed", 0)
        if total > 0:
            if now - last_print >= 3 or completed == total:
                print(
                    f"[pull] {status}: {completed * 100 / total:.1f}% "
                    f"({completed / 1e9:.2f}/{total / 1e9:.2f} GB)",
                    flush=True,
                )
                last_print = now
        elif status:
            print(f"[pull] {status}", flush=True)
            last_print = now

print("=== OLLAMA LIST & PS ===", flush=True)
print(subprocess.check_output("ollama list && ollama ps", shell=True).decode(), flush=True)
