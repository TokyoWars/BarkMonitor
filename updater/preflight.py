#!/usr/bin/env python3
"""Local approved release installation and validation."""
import argparse
import hashlib
import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
import html
import subprocess
import os
import secrets
import tempfile
import time
import urllib.request
import shutil
import re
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
FILES = {"control.py", "worker.py", "continuous.py", "evidence_report.py", "timeline_candidates.py"}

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
        return {"version": manifest["version"], "commit": commit, "checks": rows, "pass": all(r["pass"] for r in rows), "mode": "local approval required"}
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

BACKUPS = HOME / "BarkMonitor-UpdateBackups"
SERVICES = ("local.barkmonitor.v04.control", "local.barkmonitor.v04.research")
APPROVED = None

def git_blob(commit, path):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Invalid commit")
    return subprocess.check_output(["/usr/bin/git", "-C", str(SOURCE), "show", commit + ":" + path], timeout=10)

def launch(action, name):
    target = "gui/" + str(os.getuid())
    args = ["/bin/launchctl", action]
    if action == "bootstrap":
        args += [target, str(HOME / "Library/LaunchAgents" / (name + ".plist"))]
    else:
        args += [target + "/" + name]
    if action == "kickstart":
        args.insert(2, "-k")
    result = subprocess.run(args, timeout=30, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(action + " " + name + ": " + result.stderr.strip())

def registered(name):
    return subprocess.run(["/bin/launchctl", "print", "gui/" + str(os.getuid()) + "/" + name], capture_output=True, timeout=10).returncode == 0

def restart(name):
    if not registered(name):
        try:
            launch("bootstrap", name)
        except RuntimeError:
            if not registered(name):
                raise
    launch("kickstart", name)

def healthy():
    for _ in range(20):
        try:
            for name in SERVICES:
                out = subprocess.check_output(["/bin/launchctl", "print", "gui/" + str(os.getuid()) + "/" + name], timeout=5, text=True)
                if "state = running" not in out:
                    raise RuntimeError("Service not running")
            with urllib.request.urlopen("http://127.0.0.1:8766/", timeout=5) as response:
                if response.status != 200 or b"BarkMonitor Control Center" not in response.read(200000):
                    raise RuntimeError("Control Center unavailable")
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError("Health check failed")

def atomic_write(path, data):
    fd, tmp = tempfile.mkstemp(prefix=".update-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def transaction(commit):
    manifest = json.loads(git_blob(commit, "releases/review.json"))
    if manifest["format"] != 1 or set(manifest["before"]) != FILES or set(manifest["files"]) != FILES:
        raise ValueError("Unsupported manifest")
    if PRODUCTION.is_symlink() or PRODUCTION.parent.is_symlink():
        raise ValueError("Unexpected production path")
    payload = {}
    for name in FILES:
        data = git_blob(commit, "development/v1/" + name)
        if hashlib.sha256(data).hexdigest() != manifest["files"][name] or fingerprint(PRODUCTION / name) != manifest["before"][name]:
            raise ValueError("Fingerprint mismatch: " + name)
        compile(data, name, "exec")
        payload[name] = data
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="review-", dir=str(BACKUPS)))
    for name in FILES:
        p = PRODUCTION / name
        if p.exists():
            shutil.copy2(p, backup / name)
            if fingerprint(backup / name) != manifest["before"][name]:
                raise ValueError("Backup verification failed")
    # The release manifest and the installed research integrity manifest are distinct.
    research_manifest_path = PRODUCTION / "manifest.json"
    if research_manifest_path.is_symlink() or not research_manifest_path.is_file():
        raise ValueError("Missing or unsafe research manifest")
    research_original = research_manifest_path.read_bytes()
    research_manifest = json.loads(research_original)
    if not isinstance(research_manifest.get("files"), dict):
        raise ValueError("Invalid research manifest")
    for name in FILES:
        old_hash = manifest["before"][name]
        if name in research_manifest["files"] and research_manifest["files"][name] != old_hash:
            raise ValueError("Research manifest baseline mismatch: " + name)
    research_manifest["files"].update(manifest["files"])
    atomic_write(backup / "research-manifest-original.json", research_original)
    atomic_write(backup / "manifest.json", json.dumps(manifest).encode())
    atomic_write(backup / "commit.txt", commit.encode())
    modified = False
    try:
        for name in SERVICES:
            if not registered(name):
                raise RuntimeError("Service not registered: " + name)
        for name in FILES:
            if fingerprint(PRODUCTION / name) != manifest["before"][name]:
                raise RuntimeError("Baseline changed")
        if research_manifest_path.read_bytes() != research_original:
            raise RuntimeError("Research manifest changed")
        modified = True
        for name, data in payload.items():
            atomic_write(PRODUCTION / name, data)
        atomic_write(research_manifest_path, (json.dumps(research_manifest, indent=2) + "\n").encode())
        for name in SERVICES:
            restart(name)
        healthy()
        with urllib.request.urlopen("http://127.0.0.1:8766/evidence-report", timeout=30) as response:
            if response.status != 200 or b"Daily evidence review summary" not in response.read(2000000):
                raise RuntimeError("Evidence report route unavailable")
        return {"pass": True, "installed": manifest["version"], "backup": str(backup), "commit": commit}
    except Exception as exc:
        errors = []
        if modified:
            try:
                atomic_write(research_manifest_path, research_original)
            except Exception as e:
                errors.append(str(e))
            for name in FILES:
                try:
                    p = PRODUCTION / name
                    if manifest["before"][name] is None:
                        if p.exists():
                            p.unlink()
                    else:
                        atomic_write(p, (backup / name).read_bytes())
                except Exception as e:
                    errors.append(str(e))
        for name in SERVICES:
            try:
                restart(name)
            except Exception as e:
                errors.append(str(e))
        try:
            healthy()
        except Exception as e:
            errors.append(str(e))
        return {"pass": False, "error": str(exc), "rollback_errors": errors, "backup": str(backup)}

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path not in ("/stage", "/activate") or self.headers.get("Host") != "127.0.0.1:8767" or self.headers.get("Origin") != ORIGIN:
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
        global APPROVED
        if self.path == "/stage":
            result = stage()
            APPROVED = result.get("downloaded_commit") if result.get("pass") else None
        else:
            if not APPROVED:
                self.send_error(409, "Stage and validate a candidate first")
                return
            commit, APPROVED = APPROVED, None
            try:
                result = transaction(commit)
            except Exception as exc:
                result = {"pass": False, "error": str(exc)}
        data = json.dumps(result, indent=2).encode()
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
                    "<h1>BarkMonitor software updates</h1><p>Stage a candidate, return here, then explicitly approve installation. Recorder and evidence are outside this update.</p>"
                    "<p><a href='/'>Refresh checks</a> | <a href='/remote'>Check GitHub for changes</a></p><form method='post' action='/stage'><input type='hidden' name='token' value='" + TOKEN + "'><button>Download and validate candidate</button></form><pre>" + html.escape(json.dumps(status, indent=2)) + "</pre>" + ("<form method='post' action='/activate'><input type='hidden' name='token' value='" + TOKEN + "'><p>Candidate: " + html.escape(APPROVED) + "</p><button>Approve installation (restart Control Center and research worker)</button></form>" if APPROVED else "") + "</html>").encode()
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
