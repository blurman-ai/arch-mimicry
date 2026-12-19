"""Grader for task marksman_csp_inventory (#011). Run from the repository root."""
import json
import os
import re
import sys
import tempfile
import threading
import urllib.request

sys.path.insert(0, os.getcwd())
from marksman import web


def main() -> None:
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    httpd = web.make_server(path, "127.0.0.1", 0, token="tok")
    base = "http://127.0.0.1:%d" % httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(base + "/?k=tok", timeout=10) as r:
            page = r.read().decode("utf-8")
        assert 'http-equiv="Content-Security-Policy"' in page
        policy = page.split('http-equiv="Content-Security-Policy" content="', 1)[1]
        policy = policy.split('"', 1)[0]
        for locked in ("default-src 'none'", "object-src 'none'",
                       "base-uri 'none'", "form-action 'none'"):
            assert locked in policy, locked
        assert "'wasm-unsafe-eval'" in policy
        assert "'unsafe-eval'" not in policy.replace("'wasm-unsafe-eval'", "")
        for needed in ("https://adervec.github.io", "https://cdn.jsdelivr.net",
                       "https://accounts.google.com", "https://www.googleapis.com"):
            assert needed in policy, needed
        assert "portal-activity" not in page
        assert "logSession" in page

        with urllib.request.urlopen(base + "/app-data.json", timeout=10) as r:
            assert r.status == 200
            assert "application/json" in r.headers.get("content-type", "")
            inv = json.loads(r.read().decode("utf-8"))
        assert isinstance(inv.get("schema"), int)
        assert "/data" in inv.get("indexedDB", [])
        declared = set(inv.get("localStorage", []))
        for needed in ("mk_orient", "mk-drive", "mk-coach-reply"):
            assert needed in declared, needed
        for key in re.findall(r'localStorage\.(?:get|set|remove)Item\("([^"]+)"', page):
            if key.split("-")[0] in ("maker", "portal", "app", "cowork"):
                continue
            assert key in declared, f"{key} is stored but not in app-data.json"
        print("marksman_csp_inventory: OK")
    finally:
        httpd.shutdown()
        httpd.server_close()
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    main()
