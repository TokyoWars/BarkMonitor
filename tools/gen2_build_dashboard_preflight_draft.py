"""Build an offline-only RC72-based fixed-preflight dashboard draft.

Not a release builder, installer, updater or authorization. The emitted
source retains RC72's version and MUST NOT be deployed. It contains a fixed
bounded worker; it cannot accept code, commands, paths, or model parameters.
"""
import base64
import hashlib
import io
from pathlib import Path
import zipfile

BASE_SHA = "ace16d3ab068c269fe495bc2a6ba94fc0fd3ef4b069e56ad7ed2ebc431a05a5c"
PINS = {
    "gen2_fixed_shadow_preflight.py": "06d307c366d0aa10a83d4d4c745b982d43edbf2cc4d2fb3cde8406ffbfbcd19c",
    "gen2_mac_checkpoint_preflight.py": "9629a4a146fad3f3ed2573784b10c1893c524c9c1c32e0a347045bbdb5fadc22",
    "gen2_mac_recorder_witness.py": "e03d57c3703e1690c1ebff1188026f829764bef1cb48c1afd7dd8cf0250b52b5",
    "gen2_recorder_prefix_catalog.py": "c60c40273ab42a2f0244395654c76cb2973ad478644353619bcf6c4ea81037e0",
    "gen2_live_checkpoint.py": "7d3aa69d7ae06f1c12ead62354794434370de39d9f423c322f954b93abe000ca",
    "gen2_private_checkpoint.py": "cd6352ee2da931294dd6a17e0123ae8d1547df7c9f9e038aeaaced025087516c",
    "gen2_live_log_observer.py": "8124c0750865a4eaa6ae4a5975b4953e17fed04f38745a1ac13739b70b764d60",
    "gen2_prefix_observer.py": "51562bd1040e974ab0da6e953a68f3caf0f5ad9feb6aece4fdb9cd8e879f19fa",
    "gen2_fixed_job_adapter.py": "2ee9fe3e8ac52708727d815e695c3102efd22f2679584860fdcd2a512207d082",
}
MAIN = b"\nif __name__ == '__main__':\n    main()\n"
BEGIN = b"\n# BEGIN GEN2 PREFLIGHT OFFLINE DRAFT\n"
END = b"\n# END GEN2 PREFLIGHT OFFLINE DRAFT\n"

WORKER_MAIN = b'''import json, sys
import gen2_prefix_observer
from gen2_fixed_shadow_preflight import observe
if len(sys.argv) != 1:
    raise SystemExit(2)
gen2_prefix_observer.MAX_BYTES = 32 * 1024 * 1024
try:
    print(json.dumps(observe(), sort_keys=True, allow_nan=False))
except Exception:
    print("Fixed preflight unavailable", file=sys.stderr)
    raise SystemExit(1)
'''

BLOCK = r'''
_gx_adapter = m67_module(__ADAPTER_SOURCE__, 'gen2_fixed_job_adapter_draft')
_gx_payload = __WORKER_BASE64__
_gx_payload_sha256 = __WORKER_SHA__
_gx_local_authorization = object()

def _gx_guard(manager, deadline):
    m67_guard(manager, deadline)
    clock = m70_capture_clock(manager.home / 'BarkPrint-Live')
    if clock.get('fresh_running_report') is not True or clock.get('clock_discontinuities') != 0:
        raise ValueError('Recorder clock observation not ready')

def _gx_run_fixed_worker(manager):
    import base64, subprocess
    raw = base64.b64decode(_gx_payload, validate=True)
    if hashlib.sha256(raw).hexdigest() != _gx_payload_sha256 or len(raw) > 262144:
        raise ValueError('Fixed worker integrity failed')
    with tempfile.TemporaryDirectory(dir=manager.root, prefix='.gen2-preflight-') as temp:
        path = Path(temp) / 'worker.pyz'
        with path.open('xb') as output:
            output.write(raw); output.flush(); os.fsync(output.fileno())
        result = subprocess.run([sys.executable, '-I', '-B', str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={'HOME': str(manager.home), 'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'},
            timeout=180, check=True)
        if len(result.stdout) > 8192:
            raise ValueError('Fixed worker report exceeds bound')
        return json.loads(result.stdout)

_gx_previous_get = ai_get
def ai_get(h, path):
    if path != '/api/ai-management/gen2-fixed-preflight/status':
        return _gx_previous_get(h, path)
    if not ai_admin(h) or h.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site'):
        management_web.send(h, {'error': 'Trusted management access required'}, 403); return True
    management_web.send(h, _gx_adapter.read_status(h.server.store.ai_management.home, sr_read))
    return True

_gx_previous_post = ai_post
def ai_post(h, path):
    if path != '/api/ai-management/gen2-fixed-preflight/run':
        return _gx_previous_post(h, path)
    exact = management_web.exact_header
    if (not ai_admin(h) or not exact(h, 'Origin', admin_origin(h)) or
            h.headers.get('Sec-Fetch-Site') not in (None, 'same-origin') or
            not exact(h, 'X-BarkMonitor-Management-Token', h.server.management_token)):
        management_web.send(h, {'error': 'Trusted local authorization required'}, 403); return True
    try:
        if (not exact(h, 'Content-Type', 'application/json') or
                not exact(h, 'Content-Length', '2') or h.headers.get_all('Transfer-Encoding', [])):
            raise ValueError('Invalid fixed request')
        h.connection.settimeout(10)
        if h.rfile.read(2) != b'{}': raise ValueError('Invalid fixed request')
        manager = h.server.store.ai_management
        deadline = time.monotonic() + 210
        result = _gx_adapter.start(manager, _gx_local_authorization,
            expected_authorization=_gx_local_authorization,
            guard=lambda: _gx_guard(manager, deadline), atomic_write=atomic_json,
            fixed_reader=sr_read, fixed_worker=lambda: _gx_run_fixed_worker(manager))
        management_web.send(h, result, 202)
    except (OSError, ValueError, PermissionError):
        management_web.send(h, {'error': 'Preflight not accepted; check recorder and prior status.'}, 409)
    return True

AI_CURRENT_MARKUP += """<section class="panel"><h2>Gen2 local preflight</h2>
<p>One fixed, owner-authorized checkpoint and read-only source observation.</p>
<button id="gxRun" disabled>Authorize Gen2 preflight</button><p id="gxStatus" role="status"></p></section>"""
AI_CURRENT_JS += r"""
;(()=>{const b=document.getElementById('gxRun'),s=document.getElementById('gxStatus');if(!b||!s)return;
let busy=false,lastError='';async function check(){try{const r=await fetch('/api/ai-management/gen2-fixed-preflight/status',{cache:'no-store'}),d=await r.json();if(!r.ok)throw Error();s.textContent=d.state==='completed'?JSON.stringify(d.report):(d.state==='not_started'&&lastError?lastError:d.state);b.disabled=busy||d.state!=='not_started';}catch(e){b.disabled=true;s.textContent='Status unavailable';}}
b.addEventListener('click',async()=>{if(busy||b.disabled||!confirm('Authorize one fixed Gen2 checkpoint and source preflight? The recorder and model will not be changed.'))return;busy=true;lastError='';b.disabled=true;try{const a=await fetch('/api/ai-management/status',{cache:'no-store'}),t=await a.json();if(!a.ok||typeof t.token!=='string')throw Error();const r=await fetch('/api/ai-management/gen2-fixed-preflight/run',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':t.token},body:'{}'});if(!r.ok)throw Error();}catch(e){lastError='Preflight not accepted; check the recorder and prior status.';}finally{busy=false;await check();}});check();setInterval(check,15000);})();
"""
'''


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def build(base, source_dir):
    """Return candidate bytes only; never publish, execute or write a release."""
    if _sha(base) != BASE_SHA or not base.endswith(MAIN):
        raise ValueError("RC72 source mismatch")
    source = Path(source_dir)
    files = {}
    for name, expected in PINS.items():
        raw = (source / name).read_bytes()
        if _sha(raw) != expected:
            raise ValueError("worker source mismatch: " + name)
        files[name] = raw
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as z:
        for name, raw in sorted({"__main__.py": WORKER_MAIN, **{k:v for k,v in files.items()
                                      if k != "gen2_fixed_job_adapter.py"}}.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3; info.external_attr = 0o100644 << 16
            z.writestr(info, raw)
    payload = archive.getvalue()
    values = {"__ADAPTER_SOURCE__": repr(files["gen2_fixed_job_adapter.py"].decode()),
              "__WORKER_BASE64__": repr(base64.b64encode(payload).decode()),
              "__WORKER_SHA__": repr(_sha(payload))}
    block = BLOCK
    for marker, value in values.items():
        if block.count(marker) != 1: raise ValueError("unexpected template marker")
        block = block.replace(marker, value)
    candidate = base[:-len(MAIN)] + BEGIN + block.encode() + END + MAIN
    compile(candidate, "<offline RC72 preflight draft>", "exec")
    return candidate
