"""Local TCP <-> Colab SSH WebSocket bridge + SSH port forwarder (Windows/macOS/Linux).

Uses Tornado's single-threaded async WebSocket client (bundled with google-colab-cli)
so there is no SSL thread contention and no Windows OpenSSH ProxyCommand stdio corruption.
"""

import argparse
import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

from tornado.httpclient import HTTPRequest
from tornado.websocket import websocket_connect

from colab_cli.client import COLAB_CLIENT_AGENT_HEADER
from colab_cli.commands import ssh as colab_ssh


def ensure_ssh_key(identity_path: str) -> str:
    """Ensure a dedicated passwordless Ed25519 key exists for Colab SSH sessions."""
    key_path = Path(os.path.expanduser(identity_path))
    # Never touch an existing private key; colab-cli derives a missing .pub itself.
    if key_path.exists():
        return str(key_path)

    key_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"[bridge] Generating dedicated passwordless Ed25519 key: {key_path}", flush=True)
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_path), "-C", "colab-cli"],
        check=True,
    )
    return str(key_path)


async def bridge_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    session_name: str,
    identity: str,
    verbose: bool = False,
) -> None:
    peer = writer.get_extra_info("peername")
    ws = None
    try:
        sess = colab_ssh._resolve_session(session_name)
        pubkey = colab_ssh._resolve_pubkey(identity)
        ws_url = colab_ssh._build_ws_url(sess, "proxy")
        agent = COLAB_CLIENT_AGENT_HEADER
        req = HTTPRequest(
            url=ws_url,
            headers={
                colab_ssh._PUBKEY_HEADER: pubkey,
                agent["key"]: agent["value"],
            },
            request_timeout=30.0,
        )
        if verbose:
            print(f"[bridge] TCP client {peer} -> opening Colab SSH WS...", file=sys.stderr, flush=True)
        ws = await websocket_connect(req)
        if verbose:
            print("[bridge] Colab SSH WebSocket connected!", file=sys.stderr, flush=True)

        async def tcp_to_ws():
            try:
                while True:
                    data = await reader.read(65536)
                    if not data:
                        break
                    await ws.write_message(data, binary=True)
            except Exception as e:
                if verbose:
                    print(f"[bridge] tcp->ws ended: {e}", file=sys.stderr, flush=True)
            finally:
                ws.close()

        async def ws_to_tcp():
            try:
                while True:
                    msg = await ws.read_message()
                    if msg is None:
                        break
                    if isinstance(msg, str):
                        msg = msg.encode("utf-8")
                    writer.write(msg)
                    await writer.drain()
            except Exception as e:
                if verbose:
                    print(f"[bridge] ws->tcp ended: {e}", file=sys.stderr, flush=True)
            finally:
                try:
                    writer.close()
                except Exception:
                    pass

        t1 = asyncio.create_task(tcp_to_ws())
        t2 = asyncio.create_task(ws_to_tcp())
        _, pending = await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    except Exception as e:
        print(f"[bridge] Connection error: {e}", file=sys.stderr, flush=True)
    finally:
        if ws is not None:
            ws.close()
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
        if verbose:
            print(f"[bridge] TCP client {peer} closed.", file=sys.stderr, flush=True)


async def run_bridge_and_forward(args: argparse.Namespace) -> int:
    identity = ensure_ssh_key(args.identity)
    if args.bind not in ("127.0.0.1", "localhost", "::1"):
        print(f"[WARN] Binding {args.bind}: anyone who can reach it can use your GPU without a password.", flush=True)

    server = await asyncio.start_server(
        lambda r, w: bridge_client(r, w, args.session, identity, args.verbose),
        "127.0.0.1",
        args.bridge_port,
    )
    bridge_port = server.sockets[0].getsockname()[1]
    print(f"[bridge] Listening on 127.0.0.1:{bridge_port} -> Colab session '{args.session}'", flush=True)

    if args.bridge_only:
        async with server:
            await server.serve_forever()
        return 0

    ssh_cmd = [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=NUL" if sys.platform == "win32" else "UserKnownHostsFile=/dev/null",
        "-o", "LogLevel=ERROR",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=25",
        "-o", "ServerAliveCountMax=3",
        "-i", identity,
        "-p", str(bridge_port),
    ]
    if args.test_cmd:
        ssh_cmd += ["root@127.0.0.1", args.test_cmd]
        proc = await asyncio.create_subprocess_exec(*ssh_cmd)
        rc = await proc.wait()
        server.close()
        await server.wait_closed()
        return rc

    ssh_cmd += [
        "-N",
        "-L", f"{args.bind}:{args.local_port}:127.0.0.1:{args.remote_port}",
        "root@127.0.0.1",
    ]

    if sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    proc = None
    try:
        attempt = 0
        while True:
            attempt += 1
            print(
                f"[tunnel] (attempt {attempt}) Forwarding http://{args.bind}:{args.local_port} "
                f"-> Colab({args.session}) 127.0.0.1:{args.remote_port}",
                flush=True,
            )
            proc = await asyncio.create_subprocess_exec(*ssh_cmd)
            rc = await proc.wait()
            if not args.auto_reconnect:
                return rc
            print(f"[tunnel] SSH exited with code {rc}; reconnecting in 3s...", flush=True)
            await asyncio.sleep(3)
    except (KeyboardInterrupt, asyncio.CancelledError):
        return 0
    finally:
        if proc is not None and proc.returncode is None:
            proc.terminate()
            await proc.wait()
        server.close()
        await server.wait_closed()


def main() -> None:
    parser = argparse.ArgumentParser(description="Colab official SSH WebSocket port forwarder")
    parser.add_argument("-s", "--session", default="gemma4", help="Colab CLI session name")
    parser.add_argument(
        "-i",
        "--identity",
        default=str(Path.home() / ".ssh" / "id_ed25519_colab"),
        help="SSH private key path (auto-created if missing)",
    )
    parser.add_argument("--bind", default="127.0.0.1", help="Local bind address (default 127.0.0.1)")
    parser.add_argument("--local-port", type=int, default=11434, help="Local forwarded port (default 11434)")
    parser.add_argument("--remote-port", type=int, default=11434, help="Remote Colab port (default 11434)")
    parser.add_argument("--bridge-port", type=int, default=0, help="Local TCP bridge port (0 = ephemeral)")
    parser.add_argument("--bridge-only", action="store_true", help="Only run the local TCP->WS bridge")
    parser.add_argument(
        "--no-auto-reconnect",
        dest="auto_reconnect",
        action="store_false",
        help="Exit on disconnect instead of reconnecting",
    )
    parser.add_argument("--test-cmd", default=None, help="Run a one-shot SSH command and exit")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose bridge logging")
    args = parser.parse_args()
    try:
        rc = asyncio.run(run_bridge_and_forward(args))
    except KeyboardInterrupt:
        rc = 0
    sys.exit(rc)


if __name__ == "__main__":
    main()
