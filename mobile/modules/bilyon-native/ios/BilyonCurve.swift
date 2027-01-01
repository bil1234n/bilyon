import CryptoKit
import Foundation
import React
import Security

/// P-256 and random numbers from the phone's own crypto library. The calls are synchronous on purpose: each takes well
/// under a millisecond, and two phones held together can't wait. Nothing here touches the user's keys.
@objc(BilyonCurve)
final class BilyonCurve: NSObject {
  @objc static func requiresMainQueueSetup() -> Bool { false }

  private let lock = NSLock()
  private var waiting: [Int: P256.KeyAgreement.PrivateKey] = [:]
  private var count = 0

  /// `signature` is r||s.
  @objc func verify(_ publicKey: String, message: String, signature: String) -> NSNumber {
    guard let k = fromB64u(publicKey), let m = fromB64u(message), let s = fromB64u(signature),
          let key = try? P256.Signing.PublicKey(x963Representation: k),
          let sig = try? P256.Signing.ECDSASignature(rawRepresentation: s) else { return false }
    return NSNumber(value: key.isValidSignature(sig, for: m))
  }

  /// "id.publicKey". The private half never leaves this file, and the oldest go when nobody answered.
  @objc func openExchange() -> NSString {
    lock.lock()
    defer { lock.unlock() }
    let key = P256.KeyAgreement.PrivateKey()
    count += 1
    waiting[count] = key
    waiting[count - 16] = nil
    return "\(count).\(b64u(key.publicKey.x963Representation))" as NSString
  }

  /// The shared secret, once; nil when their key isn't a point on the curve.
  @objc func agree(_ id: String, theirs: String) -> NSString? {
    lock.lock()
    let mine = Int(id).flatMap { waiting.removeValue(forKey: $0) }
    lock.unlock()
    guard let mine, let raw = fromB64u(theirs), let key = try? P256.KeyAgreement.PublicKey(x963Representation: raw),
          let secret = try? mine.sharedSecretFromKeyAgreement(with: key) else { return nil }
    return b64u(secret.withUnsafeBytes { Data($0) }) as NSString
  }

  @objc func random(_ n: NSNumber) -> NSArray {
    var bytes = [UInt8](repeating: 0, count: n.intValue)
    guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else {
      fatalError("The phone has no random numbers to give") // never go on with predictable keys
    }
    return bytes.map { NSNumber(value: $0) } as NSArray
  }
}
