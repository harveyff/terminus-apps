import os, signal, subprocess, time, urllib.request, http.client

# Keep terminal failures independent of the Gateway readiness and exit status.
from contextlib import suppress
import sys

if sys.argv[1:] == ["--shell"]:
    import ctypes

    # A crashed ttyd must not leave an unattended interactive shell behind.
    parent = os.getppid()
    if (
        parent == 1
        or ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0)
        or os.getppid() != parent
    ):
        raise SystemExit(1)
    os.chdir("/home/node")
    os.execv("/bin/bash", ["bash", "-i"])

local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
now = time.monotonic
stopping = False


def stop(*_):
    global stopping
    stopping = True


for sig in (signal.SIGTERM, signal.SIGINT):
    signal.signal(sig, stop)
os.umask(0o077)
gateway = subprocess.Popen(
    ["node", "/app/openclaw.mjs", "gateway", "run"], start_new_session=True
)
tty = None
retry = probe = 0
failures = 0
delay = 1


def send(p, sig):
    if p and p.returncode is None:
        with suppress(ProcessLookupError):
            os.killpg(p.pid, sig)


def reap():
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if not pid:
            return
        for p in (gateway, tty):
            if p and p.pid == pid:
                p.returncode = os.waitstatus_to_exitcode(status)


try:
    while not stopping:
        reap()
        if gateway.returncode is not None:
            break
        if tty and tty.returncode is not None:
            print("terminal exited", tty.returncode, "retry", delay, flush=True)
            tty = None
            retry = now() + delay
            delay = min(30, delay * 2)
        if not tty and now() >= retry:
            try:
                tty = subprocess.Popen(
                    [
                        "/native/ttyd",
                        "-i",
                        "127.0.0.1",
                        "-p",
                        "7681",
                        "-W",
                        "-O",
                        "-m",
                        "2",
                        "python3",
                        "-I",
                        "-B",
                        "/native/supervise.py",
                        "--shell",
                    ],
                    start_new_session=True,
                )
                failures = 0
                probe = now() + 5
                started = now()
            except OSError:
                retry = now() + delay
                delay = min(30, delay * 2)
        if tty and now() >= probe:
            probe = now() + 5
            try:
                with local.open("http://127.0.0.1:7681/", timeout=1) as r:
                    if r.status != 200:
                        raise OSError()
                failures = 0
                if now() - started >= 30:
                    delay = 1
            except (OSError, http.client.HTTPException):
                failures += 1
                if failures >= 3:
                    send(tty, signal.SIGKILL)
        time.sleep(0.25)
finally:
    for p in (tty, gateway):
        send(p, signal.SIGTERM)
    until = now() + 45
    while now() < until:
        reap()
        if all(p is None or p.returncode is not None for p in (tty, gateway)):
            break
        time.sleep(0.2)
    for p in (tty, gateway):
        send(p, signal.SIGKILL)
raise SystemExit(0 if stopping else gateway.returncode or 1)
