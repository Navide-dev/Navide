# A backend that fetches each URL given in argv with navide_plugin_sdk.HostBridge.network_fetch
# and prints one {"done": ...} line per URL: the body's length, its SHA-256 and whether "sekret-value" is in it.
import hashlib
import json
import sys
import threading

from navide_plugin_sdk import BridgeError, HostBridge

lock = threading.Lock()


def write(frame):
    with lock:
        sys.stdout.write(json.dumps(frame) + "\n")
        sys.stdout.flush()


bridge = HostBridge(write)


def run(url):
    try:
        body = bridge.network_fetch({"kind": "call", "requestId": 1}, url, timeout=60).body
        write({"done": {"url": url, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "secret": b"sekret-value" in body}})
    except BridgeError as error:
        write({"done": {"url": url, "error": error.code}})


for url in sys.argv[1:]:
    threading.Thread(target=run, args=(url,), daemon=True).start()
for line in sys.stdin:
    bridge.handle(json.loads(line))
