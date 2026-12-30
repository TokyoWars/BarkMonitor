# Native private helper transport — source-only candidate

No new web route, daemon, connector function, remotely callable prompt,
installation, actual OS authorization, signing, trust provisioning, security
setting or production change was made. The exact existing OwnerPresence Swift
helper and Python PresenceBinding remain the local-only, dormant basis.
This candidate does not provide a finished native owner application.

## Mechanism

`native_peer.py` is a concrete fixed-helper private process transport intended
only for a **future deliberately owner-launched trusted Mac application**.
It cannot be invoked from the existing web handlers, remote connectors,
scheduler, or incoming release. Trusted local provisioning must select and
pin the immutable helper path, exact executable SHA-256, signed identifier,
Apple Developer Team ID and 40-hex code-directory hash. There are no incoming
request fields, downloaded keys, commands, or arbitrary requirement strings.
Require an authenticated, immutable local installation and a future independent
loaded-updater source observer; selected package bytes are not process proof.

1. Validate the real and effective owner UID and active macOS console owner
   through SystemConfiguration. Reject missing/mismatched identity.
2. Traverse the helper path through no-follow owner-controlled directories;
   reject symlinks, hard links, nonregular files, group/other writable paths,
   nonexecutable, too-large or changing binaries, and mismatched exact bytes.
   Use static Security.framework signature validation against the exact pinned
   Apple anchor, identifier, team and cdhash before opening the process.
   This cannot protect against arbitrary same-UID code able to change that
   owner's local installation; verified, immutable owner application/helper
   installation and independently verified OS peer identity remain essential.
3. Open **one** fixed helper executable with private inherited pipes, no shell,
   no arbitrary arguments, no environment supplied by incoming requests.
   Exact retained Swift helper blocks until challenge arrives through stdin.
   Before delivering the challenge, validate the live child PID against the
   same pinned code requirement with Security.framework
   `SecCodeCopyGuestWithAttributes` and `SecCodeCheckValidity`, ensure the
   process is still running, exact file identity unchanged, and active owner
   still valid. Mere process path, stdout text, or caller flag is not evidence.
4. Only then send the 64-hex challenge and close its pipe. The existing helper
   controls the sole fixed LocalAuthentication prompt. Read at most 512 bytes
   under a bounded timeout; require successful child exit and strict exact
   challenge/owner/schema/Boolean proof with no duplicate fields, recheck
   helper and active console. Terminate only that child on refusal/timeout.
   A refusal or timeout is not automatically retried.
5. `NativeTransport` serializes attempts, creates a sealed one-use in-memory
   object in its own process, and passes it only to the existing
   `PresenceBinding` callback. It rejects separately fabricated proof objects,
   any binding from a different transport, and missing or changed independently
   observed loaded updater hash. Every subsequent owner session check rechecks
   both active console and independently observed loaded updater source.
   Browser never creates a native challenge result; neither an owner grant
   nor readiness is established merely by the native session.

The actual platform backend uses fixed CoreFoundation, Security and
SystemConfiguration framework paths through ctypes and has not been exercised
locally on Darwin. A macOS smoke test attempts a deliberately mismatched
requirement against the existing CI process; it does **not** launch the helper
or show an authorization prompt. Positive signed-helper integration with the
real owner application, native subprocess launch, signature verification and
authentication remains to be independently tested off-production.

## Verification

`cd auto30draft && PYTHONPATH=../now-auto:../late-auto python -m unittest -v test_native_peer.py`
on Python 3.12.16: 31 discovered, 30 passed, one Darwin-only negative signature
smoke test skipped. Source files are intended for the existing draft branch
directory beside `owner_presence.py`; there run
`python -B -m unittest -v test_native_peer` and all retained tests.
A separate macOS runner should also run
`python -B -m unittest -v test_native_peer.ContractTests.test_macos_guest_mismatched_pin_rejected`.
Transport tests use mocked launch and identity observations: no real native
approval, signature-positive peer or production process proof is inferred.

## Still blocked

The native owner application's actual authenticated/local invocation and
trusted helper-signing/pin installation are absent; this source must not be
wired to HTTP or called by a scheduled task. The exact macOS backend needs
independent platform validation, positive signed peer fixture and negative
spoof/race/timeout coverage. Still also needed: sealed nonpersistent exact-origin
native WebView session transfer, no cookie leak, actual independently trusted
loaded updater source and readiness observations, verified signer/CI receipts,
off-production integrated lifecycle/rollback and real supported locally owner-
authorized opt-in. Existing mandatory production freeze and manual defaults
remain unchanged.
