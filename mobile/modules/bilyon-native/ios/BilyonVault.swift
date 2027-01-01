import Foundation
import React
import Security

/// Small secrets in the Keychain: only while the phone is unlocked, never in a backup, never on another device.
@objc(BilyonVault)
final class BilyonVault: NSObject {
  @objc static func requiresMainQueueSetup() -> Bool { false }

  private func item(_ name: String) -> [String: Any] {
    [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "app.bilyon.vault",
     kSecAttrAccount as String: name]
  }

  @objc func getItem(_ name: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                     rejecter reject: @escaping RCTPromiseRejectBlock) {
    var query = item(name)
    query[kSecReturnData as String] = true
    var found: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &found)
    switch status {
    case errSecSuccess: resolve((found as? Data).flatMap { String(data: $0, encoding: .utf8) })
    case errSecItemNotFound: resolve(nil)
    default: reject("VAULT_ERROR", "The Keychain isn't available (\(status))", nil)
    }
  }

  @objc func setItem(_ name: String, value: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                     rejecter reject: @escaping RCTPromiseRejectBlock) {
    let data: [String: Any] = [kSecValueData as String: Data(value.utf8),
                               kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
    var status = SecItemUpdate(item(name) as CFDictionary, data as CFDictionary)
    if status == errSecItemNotFound {
      status = SecItemAdd(item(name).merging(data) { _, new in new } as CFDictionary, nil)
    }
    if status == errSecSuccess { resolve(true) } else { reject("VAULT_ERROR", "Couldn't save (\(status))", nil) }
  }

  @objc func removeItem(_ name: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                        rejecter reject: @escaping RCTPromiseRejectBlock) {
    SecItemDelete(item(name) as CFDictionary)
    resolve(true)
  }
}
