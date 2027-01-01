import Foundation
import LocalAuthentication
import MachO
import React
import UIKit

/// What we can tell about the phone, and a curtain over the screen. Hints only: they switch things off, nothing relies
/// on them being honest.
@objc(BilyonGuard)
final class BilyonGuard: NSObject {
  @objc static func requiresMainQueueSetup() -> Bool { true }
  @objc var methodQueue: DispatchQueue { .main }

  private var on = false
  private var curtain: UIView?

  override init() {
    super.init()
    let center = NotificationCenter.default
    center.addObserver(self, selector: #selector(changed), name: UIScreen.capturedDidChangeNotification, object: nil)
    center.addObserver(self, selector: #selector(leaving), name: UIApplication.willResignActiveNotification, object: nil)
    center.addObserver(self, selector: #selector(changed), name: UIApplication.didBecomeActiveNotification, object: nil)
  }

  private var jailbroken: Bool {
    #if targetEnvironment(simulator)
      return false
    #else
      let paths = ["/Applications/Cydia.app", "/Applications/Sileo.app", "/Library/MobileSubstrate/MobileSubstrate.dylib",
                   "/usr/sbin/sshd", "/etc/apt", "/private/var/lib/apt", "/var/jb"]
      if paths.contains(where: { FileManager.default.fileExists(atPath: $0) }) { return true }
      let probe = "/private/bilyon-\(UUID().uuidString)"  // an app that can write here has left its sandbox
      guard (try? "x".write(toFile: probe, atomically: true, encoding: .utf8)) != nil else { return false }
      try? FileManager.default.removeItem(atPath: probe)
      return true
    #endif
  }

  /// Tools that rewrite a running app show up among its loaded libraries.
  private var injected: Bool {
    let known = ["frida", "cynject", "substrate", "cycript", "sslkillswitch", "libhooker", "ellekit"]
    return (0..<_dyld_image_count()).contains { i in
      guard let name = _dyld_get_image_name(i) else { return false }
      let path = String(cString: name).lowercased()
      return known.contains { path.contains($0) }
    }
  }

  private var debugged: Bool {
    var info = kinfo_proc()
    var size = MemoryLayout<kinfo_proc>.stride
    var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, getpid()]
    guard sysctl(&mib, 4, &info, &size, nil, 0) == 0 else { return false }
    return info.kp_proc.p_flag & P_TRACED != 0
  }

  @objc func signals(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    let context = LAContext()
    let ready = context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil)
    var emulator = false
    #if targetEnvironment(simulator)
      emulator = true
    #endif
    resolve([
      "rooted": jailbroken, "emulator": emulator, "debugger": debugged, "hooked": injected,
      "screen_lock": LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil),
      "biometrics": !ready ? "none" : context.biometryType == .faceID ? "face" : "fingerprint",
    ] as [String: Any])
  }

  @objc func protectScreen(_ on: Bool) {
    self.on = on
    changed()
  }

  /// iOS can't forbid screenshots, but it says when the screen is being recorded or mirrored, and shows a picture of
  /// the app in the app switcher: both get the curtain.
  @objc private func changed() { cover(on && UIScreen.main.isCaptured) }
  @objc private func leaving() { cover(true) }

  private func cover(_ show: Bool) {
    guard show else {
      curtain?.removeFromSuperview()
      curtain = nil
      return
    }
    guard curtain == nil, let window = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
      .flatMap(\.windows).first(where: \.isKeyWindow) else { return }
    let v = UIView(frame: window.bounds)
    v.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    v.backgroundColor = UIColor(red: 0x0C / 255, green: 0x3A / 255, blue: 0x2B / 255, alpha: 1)
    window.addSubview(v)
    curtain = v
  }
}
