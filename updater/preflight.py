#!/usr/bin/env python3
"""Independent, read-only release preflight. No production changes or restarts."""
import argparse
import hashlib
import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
import html
import subprocess
import os
import secrets
from urllib.parse import urlsplit

TOKEN = secrets.token_urlsafe(32)
ORIGIN = 'http://127.0.0.1:8767'

def remote_status():
    try:
        env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
        result = subprocess.check_output(['/usr/bin/git', '-C', str(SOURCE), 'ls-remote', '--exit-code', 'https://github.com/TokyoWars/BarkMonitor.git', 'refs/heads/main'], env=env, text=True, stderr=subprocess.DEVNULL, timeout=15)
        remote = result.split()[0]
        local = subprocess.check_output(['/usr/bin/git', '-C', str(SOURCE), 'rev-parse', 'HEAD'], text=True, timeout=5).strip()
        return {'remote_commit': remote, 'local_commit': local, 'different': remote != local}
    except Exception:
        return {'error': 'Remote check failed; verify network and Keychain access.'}


HOME = Path.home()
SOURCE = HOME / "BarkMonitor-Source"
PRODUCTION = HOME / "BarkMonitor-App" / "control-v04"
FILES = {"control.py", "worker.py", "continuous.py", "evidence_report.py"}

def fingerprint(path):
    if path.is_symlink():
        raise ValueError("Unexpected symbolic link: " + str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None

def preflight():
    try:
        manifest = json.loads((SOURCE / "releases/review.json").read_text())
        if manifest["format"] != 1 or set(manifest["files"]) != FILES or set(manifest["before"]) != FILES:
            raise ValueError("Unsupported manifest")
        rows = []
        for name in sorted(FILES):
            for kind, root, expected in (
                ("PACKAGE", SOURCE / "development/v1", manifest["files"][name]),
                ("BASELINE", PRODUCTION, manifest["before"][name]),
            ):
                rows.append({"kind": kind, "file": name, "pass": fingerprint(root / name) == expected})
        commit = subprocess.check_output(["/usr/bin/git", "-C", str(SOURCE), "rev-parse", "HEAD"], text=True, timeout=5).strip()
        return {"version": manifest["version"], "commit": commit, "checks": rows, "pass": all(r["pass"] for r in rows), "mode": "read-only preflight; activation unavailable"}
    except Exception as exc:
        return {"pass": False, "error": str(exc), "mode": "read-only preflight"}

def stage():
    try:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        git = ["/usr/bin/git", "-C", str(SOURCE)]
        subprocess.run(git + ["-c", "core.hooksPath=/dev/null", "fetch", "--no-tags", "https://github.com/TokyoWars/BarkMonitor.git", "refs/heads/main"], env=env, check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        commit = subprocess.check_output(git + ["rev-parse", "FETCH_HEAD"], text=True, timeout=5).strip()
        def blob(path):
            return subprocess.check_output(git + ["show", commit + ":" + path], timeout=5)
        manifest = json.loads(blob("releases/review.json"))
        if manifest["format"] != 1 or set(manifest["files"]) != FILES or set(manifest["before"]) != FILES:
            raise ValueError("Unsupported manifest")
        rows = []
        for name in sorted(FILES):
            data = blob("development/v1/" + name)
            rows.append({"file": name, "package": hashlib.sha256(data).hexdigest() == manifest["files"][name], "baseline": fingerprint(PRODUCTION / name) == manifest["before"][name]})
        return {"downloaded_commit": commit, "version": manifest["version"], "checks": rows, "pass": all(r["package"] and r["baseline"] for r in rows), "mode": "Git objects only; no checkout or activation"}
    except Exception:
        return {"pass": False, "error": "Download or validation failed; production untouched."}

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/stage" or self.headers.get("Host") != "127.0.0.1:8767" or self.headers.get("Origin") != ORIGIN:
            self.send_error(403)
            return
        from urllib.parse import parse_qs
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 1024 or parse_qs(self.rfile.read(n).decode()).get("token") != [TOKEN]:
                raise ValueError()
        except Exception:
            self.send_error(403)
            return
        data = json.dumps(stage(), indent=2).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != "127.0.0.1:8767":
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        if path not in ("/", "/status", "/remote"):
            self.send_error(404)
            return
        status = remote_status() if path == "/remote" else preflight()
        if path in ("/status", "/remote"):
            data = json.dumps(status, indent=2).encode()
            content_type = "application/json"
        else:
            data = ("<!doctype html><html><meta charset=utf-8><title>BarkMonitor updates</title>"
                    "<style>body{font:17px system-ui;max-width:850px;margin:40px auto;padding:16px}pre{white-space:pre-wrap}</style>"
                    "<h1>BarkMonitor software updates</h1><p>Release preflight and staging. No installation, restart or evidence modification.</p>"
                    "<p><a href='/'>Refresh checks</a> | <a href='/remote'>Check GitHub for changes</a></p><form method='post' action='/stage'><input type='hidden' name='token' value='" + TOKEN + "'><button>Download and validate candidate</button></form><pre>" + html.escape(json.dumps(status, indent=2)) + "</pre></html>").encode()
            content_type = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        status = preflight()
        print(json.dumps(status, indent=2))
        raise SystemExit(0 if status["pass"] else 1)
    HTTPServer(("127.0.0.1", 8767), Handler).serve_forever()
