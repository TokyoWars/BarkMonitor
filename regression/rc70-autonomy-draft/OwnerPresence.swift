// SOURCE-ONLY native helper prototype. Not built, signed, launched or deployed.
// No network, commands, installer, settings writes, or remote entry point.
// Run only from the future owner-initiated trusted native app using a private
// verified parent/child channel. A line from an arbitrary process is NOT proof.
import Foundation
import LocalAuthentication
import SystemConfiguration
import Darwin

func deny() -> Never { exit(1) }
let uid = getuid()
guard uid > 0 && uid == geteuid() else { deny() }
func activeOwner() -> Bool {
    var consoleUID: uid_t = 0
    var consoleGID: gid_t = 0
    guard let user = SCDynamicStoreCopyConsoleUser(nil, &consoleUID, &consoleGID) as String?,
          user != "loginwindow", user != "_mbsetupuser", user != "root" else { return false }
    return consoleUID == uid
}
guard activeOwner(), CommandLine.arguments.count == 1 else { deny() }
// The parent writes precisely 64 lowercase hex bytes, without newline,
// into the private pipe and closes it. No prompt can be selected by arguments.
let data = FileHandle.standardInput.readData(ofLength: 65)
guard data.count == 64, let challenge = String(data: data, encoding: .ascii),
      challenge.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil else { deny() }
let context = LAContext()
context.touchIDAuthenticationAllowableReuseDuration = 0
context.localizedCancelTitle = "Cancel"
var error: NSError?
guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else { deny() }
let semaphore = DispatchSemaphore(value: 0)
var authenticated = false
context.evaluatePolicy(.deviceOwnerAuthentication,
    localizedReason: "Authorize BarkMonitor local automatic dashboard update settings.") { success, _ in
    authenticated = success
    semaphore.signal()
}
guard semaphore.wait(timeout: .now() + 120) == .success, authenticated, activeOwner() else {
    context.invalidate()
    deny()
}
context.invalidate()
let result: [String: Any] = ["schema": 1, "challenge": challenge, "owner_uid": uid, "os_authentication": true]
guard let bytes = try? JSONSerialization.data(withJSONObject: result, options: [.sortedKeys]) else { deny() }
FileHandle.standardOutput.write(bytes)
