import CoreLocation
import Foundation
import React

/// One position, asked for when people shake their phones together to split a bill.
@objc(BilyonPlace)
final class BilyonPlace: NSObject, CLLocationManagerDelegate {
  @objc static func requiresMainQueueSetup() -> Bool { true }
  @objc var methodQueue: DispatchQueue { .main }

  private var manager: CLLocationManager?
  private var waiting: [RCTPromiseResolveBlock] = []

  @objc func current(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    waiting.append(resolve)
    guard manager == nil else { return }
    let m = CLLocationManager()
    m.delegate = self
    m.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
    manager = m
    DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in self?.answer(m.location) }
  }

  func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
    switch m.authorizationStatus {
    case .notDetermined: m.requestWhenInUseAuthorization()
    case .authorizedAlways, .authorizedWhenInUse: m.requestLocation()
    default: answer(nil)
    }
  }

  func locationManager(_ m: CLLocationManager, didUpdateLocations found: [CLLocation]) { answer(found.last) }
  func locationManager(_ m: CLLocationManager, didFailWithError error: Error) { answer(m.location) }

  private func answer(_ l: CLLocation?) {
    let out = l.map { ["lat": $0.coordinate.latitude, "lon": $0.coordinate.longitude] }
    waiting.forEach { $0(out) }
    waiting = []
    manager = nil
  }
}
