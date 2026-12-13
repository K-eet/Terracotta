import json
import os
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

API_HOST = "127.0.0.1"
API_PORT = 8000
API_URL = f"http://{API_HOST}:{API_PORT}"


def wait_for_api(api: subprocess.Popen[bytes]) -> None:
    deadline = monotonic() + 15
    while monotonic() < deadline:
        if api.poll() is not None:
            raise RuntimeError("API exited before it was ready")
        try:
            with urlopen(f"{API_URL}/api/health", timeout=0.25) as response:
                if json.load(response) == {"status": "ok"} and api.poll() is None:
                    return
        except HTTPError as error:
            payload = json.load(error)
            raise RuntimeError(f"API is not ready: {payload['detail']}") from None
        except (URLError, TimeoutError):
            pass
        sleep(0.1)
    raise RuntimeError("API did not become ready within 15 seconds")


def run() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((API_HOST, API_PORT))
        except OSError as error:
            raise RuntimeError(
                f"Cannot bind API to {API_URL}: {error.strerror}"
            ) from None
        listener.listen()
        fd = listener.fileno()
        with subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "api.main:app", "--fd", str(fd)],
            pass_fds=(fd,),
        ) as api:
            listener.close()
            try:
                wait_for_api(api)
                return subprocess.call(
                    [
                        "npm",
                        "--prefix",
                        "web",
                        "run",
                        "dev",
                        "--",
                        "--hostname",
                        API_HOST,
                    ],
                    env={
                        **os.environ,
                        "NEXT_TELEMETRY_DISABLED": "1",
                        "TERRACOTTA_API_URL": API_URL,
                    },
                )
            finally:
                if api.poll() is None:
                    api.terminate()


def main() -> int:
    try:
        return run()
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
