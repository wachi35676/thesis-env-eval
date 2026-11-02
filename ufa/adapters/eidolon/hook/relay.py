#!/usr/bin/env python3
"""WSL-side relay between the Windows adapter (JSON lines over TCP) and the in-QVM hook (files in
the engine's fs_homepath/<fs_game>/ufa/ folder, on the WSL ext4 filesystem).

    relay.py <dir> <port>

Requests (one JSON object per line), replies (one JSON object per line):
  {"op":"first","timeout":T}                         -> first complete state written after start
  {"op":"act","seq":S,"cmd":0|1,"a":[m,t,p,f,j,c,u,n],"seed":X,"timeout":T}
        cmd 0 (step): reply is the next state whose ack == S
        cmd 1 (reset): reply is the first state after the restart (ack == S and k == 0)
  {"op":"quit"}
Every reply is {"ok":true,"state":{...},"wall_ms":...} or {"ok":false,"error":"..."}.
A repeated seq (the adapter reconnected) gets the stored reply and acts on nothing.
"""
import json
import os
import socket
import sys
import time

D = sys.argv[1]
PORT = int(sys.argv[2])
STATE = os.path.join(D, "state.json")
ACT = os.path.join(D, "act.txt")
os.makedirs(D, exist_ok=True)


def read_state():
    try:
        with open(STATE, "rb") as f:
            b = f.read()
    except OSError:
        return None
    if not b.endswith(b"@@END\n"):
        return None
    try:
        return json.loads(b[: b.rfind(b"@@END")].decode("latin-1"))
    except ValueError:
        return None


def wait(pred, timeout):
    t0 = time.monotonic()
    while True:
        s = read_state()
        if s is not None and pred(s):
            return s
        if time.monotonic() - t0 > timeout:
            raise TimeoutError("hook state timeout")
        time.sleep(0.0001)


def write_act(seq, cmd, a, seed):
    tmp = ACT + ".tmp"
    with open(tmp, "w") as f:
        f.write("%d %d %s %d E\n" % (seq, cmd, " ".join(str(int(x)) for x in a), seed))
    os.replace(tmp, ACT)


last_n = -1
last_seq = None
last_reply = b""


def handle(req):
    global last_n, last_seq, last_reply
    t0 = time.monotonic()
    try:
        op = req.get("op")
        if op == "first":
            st = wait(lambda s: s.get("n", 0) >= 1, req.get("timeout", 120))
        elif op == "act":
            seq, cmd = int(req["seq"]), int(req.get("cmd", 0))
            if seq == last_seq:
                return last_reply
            write_act(seq, cmd, req.get("a", [0] * 8), int(req.get("seed", 0)))
            if cmd == 1:
                st = wait(lambda s: s.get("ack") == seq and s.get("k") == 0, req.get("timeout", 120))
            else:
                st = wait(lambda s: s.get("ack") == seq and s.get("n") != last_n, req.get("timeout", 60))
            last_seq = seq
        else:
            raise ValueError("bad op %r" % op)
        last_n = st.get("n")
        out = {"ok": True, "state": st, "wall_ms": (time.monotonic() - t0) * 1000}
    except Exception as e:  # report, keep serving
        return (json.dumps({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}) + "\n").encode()
    last_reply = (json.dumps(out) + "\n").encode()
    return last_reply


srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", PORT))
srv.listen(1)
while True:
    conn, _ = srv.accept()
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    buf = b""
    try:
        while True:
            while b"\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    raise ConnectionError("peer closed")
                buf += chunk
            line, buf = buf.split(b"\n", 1)
            if not line.strip():
                continue
            req = json.loads(line)
            if req.get("op") == "quit":
                sys.exit(0)
            conn.sendall(handle(req))
    except OSError:
        pass
    finally:
        conn.close()
