"""Validate the single dated operating snapshot against production and canonical docs.
No local Mac data, no release execution. Use --write only to render after updating
current-state.json from actual verified diagnostics; never infer runtime from Git.
"""
import argparse, json, pathlib, re, subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT=pathlib.Path(__file__).resolve().parent.parent
BEGIN="<!-- CURRENT-STATE:BEGIN -->"
END="<!-- CURRENT-STATE:END -->"
MANIFEST="releases/dashboard-release.json"
REF="refs/remotes/origin/dashboard-releases"
BASE="https://github.com/TokyoWars/BarkMonitor/blob/development-history/"
def require(condition,message):
    if not condition:raise ValueError(message)
def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args],text=True).strip()
def read_json(path):
    return json.loads((ROOT/path).read_text(encoding="utf8"))
def read_current_state():
    # One dated snapshot holds publication and independently observed runtime.
    # A historical publication pointer is not a second source of current truth.
    require(not (ROOT/"history/publication-state.json").exists(),"Retired publication pointer must not coexist with current state")
    return read_json("history/current-state.json")
def render_state(s):
    p,r,l,a,q,f=(s[k] for k in ("production","runtime","learning","scorer","research","release_freeze"))
    when=datetime.fromisoformat(r["replay_finished_utc"]).astimezone(ZoneInfo(s["timezone"])).strftime("%Y-%m-%d")
    fmt=lambda n:f"{n:,}"
    runtime="Mac startup source fingerprint verified" if r["verified"] else "Mac runtime verification pending"
    replay_version=r["replay_dashboard_version"]
    observation=r.get("latest_completed_replay_observation") or {}
    newer=bool(observation and datetime.fromisoformat(observation["finished_utc"])>datetime.fromisoformat(r["replay_finished_utc"]))
    replay_label="Last source-attested replay" if newer else "Last completed replay"
    learning_label="Source-attested replay acoustic learning" if newer else "Acoustic learning"
    replay_status="fresh current-release replay verified" if r["fresh_replay_verified"] else "fresh current-release replay not verified"
    lines=[BEGIN,f"## Current status — verified snapshot, {s['snapshot_date']} (Central)","",
      f"- **Dashboard:** RC{p['version']}, published manifest commit `{p['manifest_commit']}`. {runtime}; {replay_status}.",
      f"- **{replay_label}:** RC{replay_version}, {when} Central; {fmt(r['scored'])}/{fmt(r['inventory'])} scored, {r['failed']} failures, {r['warnings']} warnings. {'Protection partition verified.' if r['replay_partition_verified'] else 'Protection partition not certified.'}",
      f"- **Active ordinance scorer:** {a['recipe']}, {'provisional' if a['provisional'] else 'validated'}; {a['reference_groups']['target']} target and {a['reference_groups']['other_dog']} other-dog reference groups.",
      f"- **{learning_label}:** {fmt(l['represented'])}/{fmt(l['eligible'])} reported provisional eligible unique recordings; {fmt(l['independent_proximity'])} independent/proximity holds and {fmt(l['historical'])} historical holds. {l['kind']}.",
      f"- **Research:** {q['name']} — {q['status']}.",
      f"- **Production release:** {'FROZEN' if f['active'] else 'not frozen'} — [mandatory gate]({f['gate']}) takes precedence.",
      "", "Open issues: "+"; ".join(s["open_issues"])+".","",
      "Snapshot source: [current-state.json](history/current-state.json). Verify live before reporting newer facts.",END]
    if newer:
        when_observed=datetime.fromisoformat(observation["finished_utc"]).astimezone(ZoneInfo(s["timezone"])).strftime("%Y-%m-%d %H:%M")
        line=f"- **Newer completed replay (source version unverified):** {when_observed} Central, {fmt(observation['scored'])}/{fmt(observation['inventory'])} scored, {observation['failed']} failures, {observation['warnings']} warnings. Not a fresh current-release replay."
        latest=observation.get("learning")
        if latest:
            line+=f" Reported provisional acoustic coverage: {fmt(latest['represented'])}/{fmt(latest['eligible'])}; {fmt(latest['independent_proximity'])} direct independent/proximity and {fmt(latest['historical'])} historical holds (partition uncertified)."
        lines.insert(5,line)
    return "\n".join(lines)
def check(s,ledger,manifest,manifest_commit,head_message,document):
    p=s["production"];r=s["runtime"];l=s["learning"];release=manifest["manifest"]
    latest=max((int(v) for v,e in ledger["versions"].items() if e.get("production_commit")),default=-1)
    require(latest==p["version"],"Current state is not latest ledger-published release")
    e=ledger["versions"][str(latest)]
    require(release["version"]==f"2.2.0-rc{latest}","Production manifest version mismatch")
    require(e["sha256"]==release["sha256"]==p["sha256"],"Production source fingerprint mismatch")
    require(e["production_commit"]==p["manifest_commit"]==manifest_commit,"Manifest-changing commit mismatch")
    require(head_message.splitlines()[-1]=="BarkMonitor-Tested: "+p["sha256"],"Production HEAD check trailer missing/mismatched")
    require(not r["verified"] or r["sha256"]==p["sha256"],"Verified runtime mismatches production release")
    replay_version=r["replay_dashboard_version"]
    require(str(replay_version) in ledger["versions"] and ledger["versions"][str(replay_version)]["sha256"]==r["replay_dashboard_sha256"],"Replay source mismatch")
    require(not r["fresh_replay_verified"] or (r["verified"] and replay_version==p["version"] and r["replay_dashboard_sha256"]==p["sha256"]),"Fresh replay mismatches current runtime")
    require(0<=r["scored"]<=r["inventory"],"Replay coverage invalid")
    observation=r.get("latest_completed_replay_observation")
    if observation is not None:
        newer=datetime.fromisoformat(observation["finished_utc"])>datetime.fromisoformat(r["replay_finished_utc"])
        require(0<=observation["scored"]<=observation["inventory"],"Observed replay coverage invalid")
        if newer:
            require(observation["source_version_independently_verified"] is False and not r["fresh_replay_verified"],"Unattested newer replay cannot be fresh/current")
        latest=observation.get("learning")
        if latest:
            require(0<=latest["represented"]<=latest["eligible"]<=observation["inventory"] and latest["eligible"]+latest["independent_proximity"]+latest["historical"]<=observation["inventory"],"Observed learning coverage invalid")
            require(latest["partition_certified"] is False,"Observed replay partition cannot be certified")
    require(0<=l["represented"]<=l["eligible"]<=r["inventory"],"Learning coverage invalid")
    require(l["eligible"]+l["independent_proximity"]+l["historical"]<=r["inventory"],"Learning partitions exceed inventory")
    require(document.count(BEGIN)==document.count(END)==1,"Duplicate/missing state markers")
    require(render_state(s)==document[document.index(BEGIN):document.index(END)+len(END)],"Stale handoff: render DEVELOPMENT.md from current-state.json")
    require((ROOT/s["release_freeze"]["gate"]).is_file(),"Mandatory gate missing")
def verify_manifest_history(ledger):
    registered=read_json("history/production-manifest-history.json")["commits"]
    actual=[]
    for c in git("log","--format=%H",REF,"--",MANIFEST).splitlines():
        package=json.loads(git("show",c+":"+MANIFEST));m=package["manifest"]
        actual.append(dict(commit=c,version=m["version"],sha256=m["sha256"],base=package["base_sha256"],tested=git("show","-s","--format=%B",c).endswith("BarkMonitor-Tested: "+m["sha256"])))
    require(actual==registered,"Historical production manifest catalog is stale or inconsistent")
    index={(x["commit"],x["sha256"]) for x in actual}
    recovered=set()
    for v,e in list(ledger['versions'].items())+list(ledger.get('revisions',{}).items()):
        if e.get('production_commit'):
            pair=(e['production_commit'],e['sha256']);require(pair in index,'Indexed production commit/hash not in actual manifest history: RC'+v);recovered.add(pair)
    missing={(e['commit'],e['sha256']) for e in ledger.get('unreconstructed_manifests',[])}
    require(not recovered&missing and recovered|missing==index,'Every historical manifest must be reconstructed or explicitly marked unrecovered')
    print(f'Reconciled {len(actual)} historical manifest-changing commits: {len(recovered)} reconstructed, {len(missing)} unrecovered')
def main():
    parser=argparse.ArgumentParser();parser.add_argument("--write",action="store_true");args=parser.parse_args()
    s=read_current_state();ledger=read_json("history/release-index.json")
    path=ROOT/"DEVELOPMENT.md";doc=path.read_text(encoding="utf8")
    require(doc.count(BEGIN)==doc.count(END)==1,"Duplicate/missing state markers")
    if args.write:
        doc=doc[:doc.index(BEGIN)]+render_state(s)+doc[doc.index(END)+len(END):]
        path.write_text(doc,encoding="utf8")
    manifest=json.loads(git("show",REF+":"+MANIFEST));commit=git("log","-1","--format=%H",REF,"--",MANIFEST);message=git("show","-s","--format=%B",REF)
    check(s,ledger,manifest,commit,message,doc)
    verify_manifest_history(ledger)
    # Entry points must route to canonical state and gate, without reintroducing
    # historical status as today's status.
    for ref in ("refs/remotes/origin/main",REF):
        for path in ("README.md","ROADMAP.md"):
            text=git("show",ref+":"+path)
            require(BASE+"DEVELOPMENT.md" in text,f"{ref}:{path} lacks canonical status link")
            require(BASE+"history/NEXT-PRODUCTION-RELEASE-GATE.md" in text,f"{ref}:{path} lacks freeze gate link")
        text=git("show",ref+":AGENTS.md")
        require(BASE+"DEVELOPMENT.md" in text and BASE+"history/NEXT-PRODUCTION-RELEASE-GATE.md" in text,f"{ref}:AGENTS.md lacks canonical current instructions")
    print(f"Continuity verified: RC{s['production']['version']}, production manifest/ledger/live snapshot/rendered status agree")
if __name__=="__main__":main()
