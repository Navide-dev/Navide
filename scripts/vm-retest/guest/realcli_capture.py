# realcli_capture.py <port> <out.jsonl>: a 127.0.0.1 stand-in for the Messages API that only notes which credential a
# request carried. It writes the method, the path and a sha256 of the x-api-key value and of the Bearer token (never the
# values), then answers 401 the way the real API does for a bad key. Used by realcli.py precedence.
import hashlib, json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, OUT = int(sys.argv[1]), sys.argv[2]


def digest(v):
    return hashlib.sha256(v.encode("utf-8")).hexdigest() if v else None


class H(BaseHTTPRequestHandler):
    def _any(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n: self.rfile.read(n)
        auth = self.headers.get("Authorization") or ""
        row = {"at": time.strftime("%H:%M:%S"), "method": self.command, "path": self.path.split("?")[0],
               "x_api_key": digest(self.headers.get("x-api-key") or ""),
               "bearer": digest(auth[7:] if auth.lower().startswith("bearer ") else "")}
        with open(OUT, "a", encoding="utf-8") as f: f.write(json.dumps(row) + "\n")
        body = json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}).encode()
        self.send_response(401); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    do_GET = do_POST = do_HEAD = _any

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
