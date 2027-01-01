import CryptoKit
import Foundation
import LocalAuthentication
import React
import Security

func b64u(_ d: Data) -> String {
  d.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
    .replacingOccurrences(of: "=", with: "")
}

func fromB64u(_ s: String) -> Data? {
  var b = s.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
  while b.count % 4 != 0 { b += "=" }
  return Data(base64Encoded: b)
}

/// P-256 keys that are made inside the Secure Enclave and can't leave it.
///
/// A plain key only proves "this is the same phone" and signs silently. A user key needs Face ID or Touch ID for every
/// signature, and enrolling a new face or finger destroys it (`biometryCurrentSet`). On an iPhone with neither set up a
/// user key is made as a plain key, remembered as "soft", and the app has to check the Bilyon PIN first.
///
/// Error codes the app knows: USER_VERIFICATION_FAILED, BIO_INVALID, NO_BIOMETRICS.
@objc(BilyonSecureKey)
final class BilyonSecureKey: NSObject {
  @objc static func requiresMainQueueSetup() -> Bool { false }
  @objc var methodQueue: DispatchQueue { queue }

  private let queue = DispatchQueue(label: "app.bilyon.keys")
  private var armed: [String: (context: LAContext, alias: String, until: Date)] = [:]
  private let notes = UserDefaults.standard

  private func tag(_ alias: String) -> Data { Data("app.bilyon.key.\(alias)".utf8) }

  private var biometricsReady: Bool {
    LAContext().canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil)
  }

  private func load(_ alias: String, context: LAContext? = nil) -> SecKey? {
    var query: [String: Any] = [
      kSecClass as String: kSecClassKey,
      kSecAttrApplicationTag as String: tag(alias),
      kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
      kSecReturnRef as String: true,
    ]
    if let context { query[kSecUseAuthenticationContext as String] = context }
    var item: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess, let item else { return nil }
    return (item as! SecKey)
  }

  private func point(_ key: SecKey) -> String? {
    guard let pub = SecKeyCopyPublicKey(key), let raw = SecKeyCopyExternalRepresentation(pub, nil) as Data? else { return nil }
    return b64u(raw)  // 65 bytes, uncompressed
  }

  private func make(_ alias: String, perUse: Bool) throws -> SecKey {
    var error: Unmanaged<CFError>?
    let flags: SecAccessControlCreateFlags = perUse ? [.privateKeyUsage, .biometryCurrentSet] : .privateKeyUsage
    guard let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly, flags, &error)
    else { throw error!.takeRetainedValue() as Error }
    var attributes: [String: Any] = [
      kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
      kSecAttrKeySizeInBits as String: 256,
      kSecPrivateKeyAttrs as String: [
        kSecAttrIsPermanent as String: true,
        kSecAttrApplicationTag as String: tag(alias),
        kSecAttrAccessControl as String: access,
      ] as [String: Any],
    ]
    if SecureEnclave.isAvailable { attributes[kSecAttrTokenID as String] = kSecAttrTokenIDSecureEnclave }
    guard let key = SecKeyCreateRandomKey(attributes as CFDictionary, &error) else {
      throw error!.takeRetainedValue() as Error
    }
    return key
  }

  @objc func isHardwareBacked(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    resolve(SecureEnclave.isAvailable)
  }

  @objc func keyLevel(_ alias: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                      rejecter reject: @escaping RCTPromiseRejectBlock) {
    resolve(SecureEnclave.isAvailable ? "enclave" : "software")
  }

  @objc func generateKey(_ alias: String, userAuth: Bool, resolver resolve: @escaping RCTPromiseResolveBlock,
                         rejecter reject: @escaping RCTPromiseRejectBlock) {
    do {
      let key: SecKey
      if let existing = load(alias) {
        key = existing
      } else {
        let perUse = userAuth && biometricsReady
        key = try make(alias, perUse: perUse)
        notes.set(userAuth && !perUse, forKey: "bilyon.soft.\(alias)")
        notes.set(perUse, forKey: "bilyon.peruse.\(alias)")
      }
      resolve(point(key))
    } catch {
      reject("KEY_ERROR", error.localizedDescription, error)
    }
  }

  @objc func getPublicKey(_ alias: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                          rejecter reject: @escaping RCTPromiseRejectBlock) {
    resolve(load(alias).flatMap(point))
  }

  private func isPerUse(_ alias: String) -> Bool { notes.bool(forKey: "bilyon.peruse.\(alias)") }
  private func isSoft(_ alias: String) -> Bool { notes.bool(forKey: "bilyon.soft.\(alias)") }

  private func finish(_ alias: String, _ context: LAContext?, _ messageB64u: String, _ resolve: RCTPromiseResolveBlock,
                      _ reject: RCTPromiseRejectBlock) {
    guard let message = fromB64u(messageB64u) else { return reject("KEY_ERROR", "Bad message", nil) }
    // A user key disappears by itself when the enrolled faces or fingers change.
    guard let key = load(alias, context: context) else {
      return reject(isPerUse(alias) ? "BIO_INVALID" : "KEY_ERROR", "This phone no longer has that key", nil)
    }
    var error: Unmanaged<CFError>?
    guard let sig = SecKeyCreateSignature(key, .ecdsaSignatureMessageX962SHA256, message as CFData, &error) as Data? else {
      return reject("USER_VERIFICATION_FAILED", "Confirm again", error?.takeRetainedValue())
    }
    resolve(b64u(sig))
  }

  private func prompt(_ reason: String, _ reject: @escaping RCTPromiseRejectBlock, then: @escaping (LAContext) -> Void) {
    let context = LAContext()
    context.localizedFallbackTitle = ""  // no "enter passcode": our own PIN is the fallback
    context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, localizedReason: reason) { ok, error in
      self.queue.async {
        guard ok else {
          let code = (error as? LAError)?.code
          let none = code == .biometryNotEnrolled || code == .biometryNotAvailable
          return reject(none ? "NO_BIOMETRICS" : "USER_VERIFICATION_FAILED", error?.localizedDescription ?? "Not recognised", error)
        }
        then(context)
      }
    }
  }

  /// ECDSA-SHA256, DER. A "soft" user key signs silently on a phone that still has no biometrics; by then the app has
  /// checked the PIN.
  @objc func sign(_ alias: String, messageB64u: String, reason: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                  rejecter reject: @escaping RCTPromiseRejectBlock) {
    if isPerUse(alias) || (isSoft(alias) && biometricsReady) {
      prompt(reason, reject) { context in
        self.finish(alias, context, messageB64u, resolve, reject)
        context.invalidate()
      }
    } else {
      finish(alias, nil, messageB64u, resolve, reject)
    }
  }

  /// Ask now, sign later: the match unlocks exactly one signature, and only for a minute.
  @objc func authorize(_ alias: String, reason: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                       rejecter reject: @escaping RCTPromiseRejectBlock) {
    prompt(reason, reject) { context in
      let handle = UUID().uuidString
      self.armed[handle] = (context, alias, Date().addingTimeInterval(60))
      self.queue.asyncAfter(deadline: .now() + 60) { self.drop(handle) }
      resolve(handle)
    }
  }

  @discardableResult private func drop(_ handle: String) -> Bool {
    guard let a = armed.removeValue(forKey: handle) else { return false }
    a.context.invalidate()
    return true
  }

  @objc func signAuthorized(_ handle: String, messageB64u: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                            rejecter reject: @escaping RCTPromiseRejectBlock) {
    guard let a = armed.removeValue(forKey: handle), a.until > Date() else {
      return reject("USER_VERIFICATION_FAILED", "Confirm again", nil)
    }
    finish(a.alias, a.context, messageB64u, resolve, reject)
    a.context.invalidate()
  }

  @objc func discardAuthorized(_ handle: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                               rejecter reject: @escaping RCTPromiseRejectBlock) {
    resolve(drop(handle))
  }

  /// HMAC-SHA256 whose key only the Secure Enclave can work out: it is the enclave key agreed with itself. That makes
  /// an offline PIN check impossible to run anywhere but on this phone.
  @objc func mac(_ alias: String, messageB64u: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                 rejecter reject: @escaping RCTPromiseRejectBlock) {
    do {
      let name = "mac.\(alias)"
      let key = try load(name) ?? make(name, perUse: false)
      guard let pub = SecKeyCopyPublicKey(key), let message = fromB64u(messageB64u) else {
        return reject("KEY_ERROR", "Bad message", nil)
      }
      var error: Unmanaged<CFError>?
      let options: [String: Any] = [
        SecKeyKeyExchangeParameter.requestedSize.rawValue as String: 32,
        SecKeyKeyExchangeParameter.sharedInfo.rawValue as String: Data("bilyon-mac-v1".utf8),
      ]
      guard let secret = SecKeyCopyKeyExchangeResult(key, .ecdhKeyExchangeStandardX963SHA256, pub, options as CFDictionary,
                                                     &error) as Data? else {
        return reject("KEY_ERROR", "Couldn't use the key", error?.takeRetainedValue())
      }
      resolve(b64u(Data(HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: secret)))))
    } catch {
      reject("KEY_ERROR", error.localizedDescription, error)
    }
  }

  @objc func deleteKey(_ alias: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                       rejecter reject: @escaping RCTPromiseRejectBlock) {
    for name in [alias, "mac.\(alias)"] {
      SecItemDelete([kSecClass as String: kSecClassKey, kSecAttrApplicationTag as String: tag(name)] as CFDictionary)
    }
    notes.removeObject(forKey: "bilyon.soft.\(alias)")
    notes.removeObject(forKey: "bilyon.peruse.\(alias)")
    resolve(true)
  }
}
