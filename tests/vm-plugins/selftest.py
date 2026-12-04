#!/usr/bin/env python3
# selftest.py <probe binary> : run the probe backend against a minimal stand-in Host and guest/fakesvc.py, on this
# machine, before a VM round. Not the product: the stand-in implements only the C2 `network` port (fetch,
# websocket_*) the way C2 describes it, and C3's secret slot fill + redaction, so the probe's own logic (wire
# frames, the WebSocket round trip, both channel adapters, channel.send) is checked without Navide.
#   python3 tests/vm-plugins/selftest.py tests/vm-plugins/dist/<host target>/bin-probe
# Starts fakesvc.py on 127.0.0.1:48780 (its PID is recorded and ended at the end). Exit 0 when every check passes.
import base64, json, os, pathlib, queue, secrets, socket, struct, subprocess, sys, tempfile, threading, time, urllib.request

HERE = pathlib.Path(__file__).resolve().parent
FAKESVC = HERE.parents[1] / "scripts" / "vm-retest" / "guest" / "fakesvc.py"
SVC = "http://127.0.0.1:48780"
PART = 8
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
RUNTIME = {"pluginId": "vmprobe.probe-channel", "packageVersion": "1.0.0", "workspaceId": None, "instanceId": None,
           "contributionKey": None, "hostWindowId": None, "initiator": {"kind": "user", "id": "selftest"}}


class Host:
    def __init__(self, exe, home, token):
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={**os.environ, "HOME": home}, text=True, bufsize=1)
        self.token = token; self.answers = {}; self.events = queue.Queue(); self.sockets = {}; self.n = 0; self.lock = threading.Lock()
        threading.Thread(target=self.read, daemon=True).start()

    def send(self, frame):
        with self.lock: self.p.stdin.write(json.dumps(frame) + "\n"); self.p.stdin.flush()

    def call(self, name, args, timeout=30):
        self.n += 1; i = self.n
        self.send({"jsonrpc": "2.0", "id": i, "method": "navide/call", "params": {"_meta": META, "name": name, "arguments": args, "runtime": RUNTIME}})
        end = time.time() + timeout
        while time.time() < end:
            if i in self.answers: return self.answers.pop(i)
            time.sleep(0.05)
        raise TimeoutError(name)

    def read(self):
        for line in self.p.stdout:
            f = json.loads(line)
            if f.get("method") == "navide/host/call": threading.Thread(target=self.bridge, args=(f,), daemon=True).start()
            elif f.get("method") == "notifications/navide/event": self.events.put(f["params"])
            elif "id" in f and f.get("method") is None: self.answers[f["id"]] = f

    def fill(self, text): return text.replace("{{secret.r1.token}}", self.token).replace("{{secret.r2.token}}", self.token)
    def redact(self, text): return text.replace(self.token, "[redacted]")
    def ok(self, i, value): self.send({"jsonrpc": "2.0", "id": i, "result": {"resultType": "complete", "value": value}})
    def err(self, i, code): self.send({"jsonrpc": "2.0", "id": i, "error": {"code": 1000, "message": code, "data": {"code": code}}})

    def bridge(self, f):
        i, p = f["id"], f["params"]; a = p["arguments"]; op = p["operation"]
        if p["port"] != "network": return self.err(i, "CAPABILITY_DENIED")
        if op == "fetch":
            if "{{secret." in json.dumps(a) and "{{secret.r" not in json.dumps(a): return self.err(i, "INVALID_ARGUMENT")
            rq = urllib.request.Request(self.fill(a["url"]), (self.fill(a["body"]).encode() if a.get("body") else None), {k: self.fill(v) for k, v in (a.get("headers") or {}).items()}, method=a.get("method", "GET"))
            try:
                with urllib.request.urlopen(rq, timeout=10) as r: status, body = r.status, r.read().decode()
            except urllib.error.HTTPError as e: status, body = e.code, e.read().decode()
            except OSError: return self.err(i, "BACKEND_UNAVAILABLE")
            return self.ok(i, {"status": status, "statusText": "", "headers": {}, "url": a["url"], "body": self.redact(body), "bodyEncoding": "utf8", "bodyBytes": len(body), "truncated": False})
        if op == "websocket_open":
            u = urllib.parse.urlparse(self.fill(a["url"])); s = socket.create_connection((u.hostname, u.port), 10)
            key = base64.b64encode(secrets.token_bytes(16)).decode()
            s.sendall(f"GET {u.path}{'?' + u.query if u.query else ''} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
            buf = b""
            while b"\r\n\r\n" not in buf: buf += s.recv(4096)
            if b" 101 " not in buf.split(b"\r\n")[0]: return self.err(i, "BACKEND_UNAVAILABLE")
            sid = "s" + secrets.token_hex(3); self.sockets[sid] = s; origin = p["origin"]
            self.send({"jsonrpc": "2.0", "method": "navide/host/event", "params": {"origin": origin, "event": "network.websocket.open", "payload": {"socketId": sid, "protocol": ""}}})
            f_ = s.makefile("rb")
            while True:
                h = f_.read(2)
                if len(h) < 2: break
                n = h[1] & 127
                if n == 126: n = struct.unpack(">H", f_.read(2))[0]
                data = f_.read(n)
                if h[0] & 15 == 8: break
                # Parts of PART bytes with more: true but on the last, like the Host's 32 KiB parts (small here, to exercise joining).
                whole = self.redact(data.decode()).encode(); cuts = [whole[k:k + PART] for k in range(0, len(whole), PART)] or [b""]
                for k, part in enumerate(cuts):
                    self.send({"jsonrpc": "2.0", "method": "navide/host/event", "params": {"origin": origin, "event": "network.websocket.message", "payload": {"socketId": sid, "data": base64.b64encode(part).decode(), "encoding": "base64", "text": True, "more": k < len(cuts) - 1}}})
            return self.ok(i, {"socketId": sid, "code": 1000, "reason": "", "wasClean": True})
        if op == "websocket_send":
            d = a["data"].encode(); m = secrets.token_bytes(4)
            self.sockets[a["socketId"]].sendall(b"\x81" + bytes([0x80 | len(d)]) + m + bytes(b ^ m[k % 4] for k, b in enumerate(d)))
            return self.ok(i, {"sent": True})
        if op == "websocket_close":
            s = self.sockets.pop(a["socketId"], None)
            if s: s.sendall(b"\x88\x80" + secrets.token_bytes(4)); s.shutdown(socket.SHUT_RDWR)
            return self.ok(i, {"closing": True})
        self.err(i, "METHOD_NOT_FOUND")


def main():
    exe = sys.argv[1]; work = pathlib.Path(tempfile.mkdtemp(prefix="vmprobe-selftest-")); home = work / "home"; home.mkdir()
    svc = subprocess.Popen([sys.executable, str(FAKESVC), str(work)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(2)
    results = []
    def check(name, ok, detail=""): ok = bool(ok); results.append(ok); print(("PASS " if ok else "FAIL ") + name + ("" if ok else f" :: {str(detail)[:400]}"), flush=True)
    try:
        token = json.loads((work / "fake-tokens.json").read_text())["chat"]; h = Host(exe, str(home), token)
        step = lambda s: h.call("probe.step", {"step": s})["result"]["value"]
        v = step({"label": "f", "kind": "bridge", "port": "network", "operation": "fetch", "arguments": {"url": SVC + "/ok"}})
        check("fetch through the network port", v["ok"] and "vmprobe" in v["value"]["body"], v)
        v = step({"label": "w", "kind": "ws", "url": "ws://127.0.0.1:48780/echo", "send": "hello-ws-joined-from-parts"})
        check("WebSocket open/send/receive/close, parts joined", v.get("ok") and v.get("received") == "hello-ws-joined-from-parts" and v.get("closed") and v.get("parts", 0) >= 2, v)
        v = step({"label": "n", "kind": "native", "op": "write"}); check("native own-dir write", v["ok"], v)
        h.send({"jsonrpc": "2.0", "id": "sub-1", "method": "subscriptions/listen", "params": {"_meta": META, "notifications": {"dev.navide/pluginEvents": ["channel.inbound", "channel.status"]}, "runtime": RUNTIME}})
        time.sleep(0.5)
        for ref, adapter in (("r1", "poll"), ("r2", "ws")):
            h.call("channel.start", {"ref": ref, "adapterId": adapter, "account": "a", "config": {"server_url": SVC}})
            time.sleep(3)
            nonce = "in-" + secrets.token_hex(3)
            urllib.request.urlopen(urllib.request.Request(SVC + "/_test/say", json.dumps({"text": nonce}).encode(), {"Content-Type": "application/json"}), timeout=5)
            got = None; end = time.time() + 15
            while time.time() < end and got is None:
                try:
                    e = h.events.get(timeout=1)
                    if e["event"] == "channel.inbound" and e["payload"]["message"]["text"] == nonce and e["payload"]["ref"] == ref: got = e
                except queue.Empty: pass
            check(f"channel {adapter}: inbound event", got is not None)
            a = h.call("channel.send", {"ref": ref, "chatId": "vmchat1", "threadId": None, "text": "reply-" + adapter})
            st = json.loads(urllib.request.urlopen(SVC + "/_test/state", timeout=5).read())
            check(f"channel {adapter}: channel.send reaches the service", any(m["text"] == "reply-" + adapter for m in st["sent"]) and a["result"]["value"]["messageId"], a)
            h.call("channel.stop", {"ref": ref})
        dbg = (home / "channel-debug.json").read_text()
        check("token never in what the probe saw; redaction marker seen", token not in dbg and "[redacted]" in dbg)
        h.p.stdin.close(); h.p.wait(5)
    finally:
        svc.terminate(); svc.wait(5)
    print(f"{sum(results)}/{len(results)} passed"); return 0 if all(results) else 1


if __name__ == "__main__":
    import urllib.parse, urllib.error
    sys.exit(main())
