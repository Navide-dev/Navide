# fakesvc.py <root> : local stand-ins for the plugin acceptance probes, 127.0.0.1 only, stdlib only.
#   http://127.0.0.1:48780  (also reached as http://localhost:48780)
#     GET  /ok                         {"ok": true, "probe": "vmprobe"}        (C2 declared fetch)
#     GET  /echo-headers               the request headers as JSON            (C2 slot checks)
#     WS   /echo                       echoes every text message               (C2 WebSocket round trip)
#     GET  /bot<token>/getUpdates      fake chat, polling (C3 adapter "poll")
#     POST /bot<token>/sendMessage     fake chat, replies from Navide
#     WS   /ws?token=<token>           fake chat, push (C3 adapter "ws")
#     POST /_test/say {"text", "chat_id"?, "sender_name"?}   queue one inbound chat message (both adapters)
#     GET  /_test/state                what the fake chat saw (sent messages, whether each request carried the token)
#   https://127.0.0.1:48790  fake Git smart-HTTP (git http-backend), Basic auth vmprobe:<git token>     (G6)
#     needs openssl for its self-signed certificate; without it only the chat/HTTP half runs.
# Fake tokens are made at start (concatenated at run time), kept in <root>/fake-tokens.json (0600), and never
# logged: the state endpoint reports only whether a request carried the right one.
import base64, hashlib, http.server, json, os, pathlib, secrets, shutil, socket, socketserver, ssl, struct, subprocess, sys, threading, time, urllib.parse

ROOT = pathlib.Path(sys.argv[1]); PORT = 48780; GIT_PORT = 48790
TOK = ROOT / "fake-tokens.json"
if TOK.exists():
    tokens = json.loads(TOK.read_text())
else:
    tokens = {"chat": "vmp" + "chat" + secrets.token_hex(10), "git": "vmp" + "git" + secrets.token_hex(10)}
    TOK.write_text(json.dumps(tokens)); os.chmod(TOK, 0o600)
LOG = ROOT / "fakesvc.log"
lock = threading.Lock()
chat = {"next_id": 1, "queue": [], "sent": [], "requests": {"with_token": 0, "without_token": 0, "redaction_marker": 0}, "ws_clients": []}

def log(*a):
    with lock, LOG.open("a", encoding="utf-8") as f: f.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a) + "\n")

def ws_accept(key): return base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()

def ws_send(sock, text):
    d = text.encode(); h = b"\x81"; n = len(d)
    h += bytes([n]) if n < 126 else (b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n))
    sock.sendall(h + d)

def ws_recv(f):
    """One text message from a client (masked frames), or None when the socket closes."""
    out = b""
    while True:
        h = f.read(2)
        if len(h) < 2: return None
        op, n = h[0] & 15, h[1] & 127
        if n == 126: n = struct.unpack(">H", f.read(2))[0]
        elif n == 127: n = struct.unpack(">Q", f.read(8))[0]
        mask = f.read(4) if h[1] & 128 else b"\0\0\0\0"
        p = bytes(b ^ mask[i % 4] for i, b in enumerate(f.read(n)))
        if op == 8: return None
        if op in (9, 10): continue
        out += p
        if h[0] & 128: return out.decode("utf-8", "replace")

def token_seen(text):
    """Classify a request: did it carry the real chat token (the Host filled the slot), none, or a literal slot?"""
    with lock:
        if tokens["chat"] in text: chat["requests"]["with_token"] += 1; return True
        chat["requests"]["without_token"] += 1
        if "{{secret." in text or "[redacted]" in text: chat["requests"]["redaction_marker"] += 1
        return False

class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def reply(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def body(self):
        n = int(self.headers.get("Content-Length") or 0); return self.rfile.read(n) if n else b""
    def upgrade(self):
        self.send_response(101); self.send_header("Upgrade", "websocket"); self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws_accept(self.headers["Sec-WebSocket-Key"])); self.end_headers(); self.wfile.flush()
        self.close_connection = True
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        if self.headers.get("Upgrade", "").lower() == "websocket":
            if u.path == "/echo":
                self.upgrade(); log("ws echo open")
                while (m := ws_recv(self.rfile)) is not None: ws_send(self.connection, m)
                return
            if u.path == "/ws":
                ok = token_seen(q.get("token", [""])[0]); self.upgrade(); log("chat ws open token_ok", ok)
                if not ok: return
                with lock: chat["ws_clients"].append(self.connection)
                while ws_recv(self.rfile) is not None: pass
                with lock: chat["ws_clients"].remove(self.connection)
                return
        if u.path == "/ok": return self.reply(200, {"ok": True, "probe": "vmprobe"})
        if u.path == "/echo-headers": return self.reply(200, {"headers": {k: v for k, v in self.headers.items()}})
        if u.path == "/_test/state":
            with lock: return self.reply(200, {"sent": chat["sent"], "requests": chat["requests"], "queued": len(chat["queue"]), "ws_clients": len(chat["ws_clients"])})
        if u.path.startswith("/bot") and u.path.endswith("/getUpdates"):
            ok = token_seen(u.path)
            if not ok: return self.reply(401, {"ok": False, "description": "bad token"})
            off = int(q.get("offset", ["0"])[0])
            with lock: res = [m for m in chat["queue"] if m["update_id"] >= off]
            # seen_token echoes what the service received; the Host must redact it before the probe sees it.
            return self.reply(200, {"ok": True, "result": res, "seen_token": tokens["chat"]})
        self.reply(404, {"ok": False})
    def do_POST(self):
        u = urllib.parse.urlparse(self.path); raw = self.body()
        if u.path == "/_test/say":
            d = json.loads(raw or b"{}")
            with lock:
                uid = chat["next_id"]; chat["next_id"] += 1
                m = {"update_id": uid, "message": {"chat_id": d.get("chat_id", "vmchat1"), "sender_id": d.get("sender_id", "vmuser1"),
                     "sender_name": d.get("sender_name", "VM Tester"), "text": d.get("text", ""), "message_id": f"m{uid}", "is_direct": True}}
                chat["queue"].append(m); clients = list(chat["ws_clients"])
            for c in clients:
                try: ws_send(c, json.dumps({"type": "message", **m["message"]}))
                except OSError: pass
            return self.reply(200, {"ok": True, "update_id": uid, "ws_clients": len(clients)})
        if u.path.startswith("/bot") and u.path.endswith("/sendMessage"):
            ok = token_seen(u.path)
            if not ok: return self.reply(401, {"ok": False})
            d = json.loads(raw or b"{}")
            with lock: mid = f"s{len(chat['sent']) + 1}"; chat["sent"].append({"message_id": mid, "chat_id": d.get("chat_id"), "text": d.get("text"), "at": time.time()})
            log("chat send", mid, str(d.get("text"))[:80])
            return self.reply(200, {"ok": True, "result": {"message_id": mid}, "seen_token": tokens["chat"]})
        self.reply(404, {"ok": False})

class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True; allow_reuse_address = True

def git_server():
    """https://127.0.0.1:48790/<repo>.git through git http-backend; Basic auth vmprobe:<git token>."""
    if not shutil.which("openssl") or not shutil.which("git"): log("git server: openssl or git missing, not started"); return
    d = ROOT / "fakegit"; repos = d / "repos"; repos.mkdir(parents=True, exist_ok=True)
    crt, key = d / "cert.pem", d / "key.pem"
    if not crt.exists():
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=127.0.0.1",
                        "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(key), "-out", str(crt)], check=True, capture_output=True)
    if not (repos / "probe.git").exists():
        subprocess.run(["git", "init", "--bare", "-q", str(repos / "probe.git")], check=True)
        subprocess.run(["git", "-C", str(repos / "probe.git"), "config", "http.receivepack", "true"], check=True)
    want = "Basic " + base64.b64encode(("vmprobe:" + tokens["git"]).encode()).decode()
    stats = {"authorized": 0, "refused": 0}
    class G(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def handle_one(self, method):
            if self.headers.get("Authorization") != want:
                stats["refused"] += 1; (d / "stats.json").write_text(json.dumps(stats))
                self.send_response(401); self.send_header("WWW-Authenticate", 'Basic realm="vmprobe"'); self.send_header("Content-Length", "0"); self.end_headers(); return
            stats["authorized"] += 1; (d / "stats.json").write_text(json.dumps(stats))
            u = urllib.parse.urlparse(self.path); n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n) if n else b""
            env = {**os.environ, "GIT_PROJECT_ROOT": str(repos), "GIT_HTTP_EXPORT_ALL": "1", "PATH_INFO": u.path, "QUERY_STRING": u.query,
                   "REQUEST_METHOD": method, "CONTENT_TYPE": self.headers.get("Content-Type", ""), "REMOTE_USER": "vmprobe", "CONTENT_LENGTH": str(len(body))}
            out = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True).stdout
            head, _, rest = out.partition(b"\r\n\r\n")
            status = 200
            hdrs = [l.split(b":", 1) for l in head.split(b"\r\n") if b":" in l]
            for k, v in hdrs:
                if k.strip().lower() == b"status": status = int(v.split()[0])
            self.send_response(status)
            for k, v in hdrs:
                if k.strip().lower() != b"status": self.send_header(k.decode().strip(), v.decode().strip())
            self.send_header("Content-Length", str(len(rest))); self.end_headers(); self.wfile.write(rest)
        def do_GET(self): self.handle_one("GET")
        def do_POST(self): self.handle_one("POST")
    srv = S(("127.0.0.1", GIT_PORT), G)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(str(crt), str(key))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    log("git server on", GIT_PORT); srv.serve_forever()

if __name__ == "__main__":
    threading.Thread(target=git_server, daemon=True).start()
    log("fakesvc on", PORT, "pid", os.getpid())
    # "localhost" may resolve to ::1 first; answer there too when the guest has IPv6 loopback.
    class S6(S): address_family = socket.AF_INET6
    try: threading.Thread(target=S6(("::1", PORT), H).serve_forever, daemon=True).start()
    except OSError as e: log("no ::1 listener:", e)
    S(("127.0.0.1", PORT), H).serve_forever()
