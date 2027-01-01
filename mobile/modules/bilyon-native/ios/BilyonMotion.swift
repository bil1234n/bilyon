import React
import CoreMotion
import Foundation

/// Streams gravity-free linear acceleration (m/s^2) and rotation rate (rad/s) at a fixed rate.
@objc(BilyonMotion)
final class BilyonMotion: RCTEventEmitter {
  private let manager = CMMotionManager()
  private let queue = OperationQueue()
  private var listening = false

  override static func requiresMainQueueSetup() -> Bool { false }
  override func supportedEvents() -> [String]! { ["BilyonMotionSample"] }
  override func startObserving() { listening = true }
  override func stopObserving() { listening = false }

  @objc func start(_ hz: NSNumber, resolver resolve: RCTPromiseResolveBlock, rejecter reject: RCTPromiseRejectBlock) {
    guard manager.isDeviceMotionAvailable else { reject("E_UNAVAILABLE", "Device motion unavailable", nil); return }
    manager.deviceMotionUpdateInterval = 1.0 / max(10.0, min(200.0, hz.doubleValue))
    manager.startDeviceMotionUpdates(to: queue) { [weak self] motion, _ in
      guard let self = self, self.listening, let m = motion else { return }
      let g = 9.80665
      self.sendEvent(withName: "BilyonMotionSample", body: [
        "t": m.timestamp * 1000.0,
        "ax": m.userAcceleration.x * g, "ay": m.userAcceleration.y * g, "az": m.userAcceleration.z * g,
        "gx": m.rotationRate.x, "gy": m.rotationRate.y, "gz": m.rotationRate.z,
      ])
    }
    resolve(true)
  }

  @objc func stop(_ resolve: RCTPromiseResolveBlock, rejecter reject: RCTPromiseRejectBlock) {
    manager.stopDeviceMotionUpdates()
    resolve(true)
  }
}
