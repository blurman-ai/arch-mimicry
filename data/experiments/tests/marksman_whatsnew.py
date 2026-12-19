"""Grader for task marksman_whatsnew (#011). Run from the repository root."""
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
        with urllib.request.urlopen(base + "/whatsnew.json", timeout=10) as r:
            assert r.status == 200
            assert "application/json" in r.headers.get("content-type", "")
            entries = json.loads(r.read().decode("utf-8"))
        assert isinstance(entries, list) and entries
        dates = []
        for entry in entries:
            assert set(entry) == {"date", "items"}, entry
            assert re.match(r"^\d{4}-\d{2}-\d{2}$", entry["date"]), entry
            assert isinstance(entry["items"], list) and entry["items"]
            assert all(isinstance(item, str) and item.strip() for item in entry["items"])
            dates.append(entry["date"])
        assert dates == sorted(dates, reverse=True), dates

        with urllib.request.urlopen(base + "/?k=tok", timeout=10) as r:
            page = r.read()
        for name in (b"app-name", b"app-version", b"app-whatsnew",
                     b"app-license", b"app-source", b"app-data-note"):
            assert b'<meta name="' + name + b'"' in page, name
        assert b'<meta name="app-whatsnew" content="whatsnew.json">' in page
        print("marksman_whatsnew: OK")
    finally:
        httpd.shutdown()
        httpd.server_close()
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    main()
