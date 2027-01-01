import AVFoundation
import Foundation
import React

/// Says a payment out loud with the phone's own voice. False when there is no voice for that language.
@objc(BilyonVoice)
final class BilyonVoice: NSObject {
  @objc static func requiresMainQueueSetup() -> Bool { false }
  @objc var methodQueue: DispatchQueue { .main }

  private let voice = AVSpeechSynthesizer()

  @objc func speak(_ text: String, language: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                   rejecter reject: @escaping RCTPromiseRejectBlock) {
    guard let v = AVSpeechSynthesisVoice(language: language == "am" ? "am-ET" : "en-US") else { return resolve(false) }
    try? AVAudioSession.sharedInstance().setCategory(.playback, options: .duckOthers)
    let u = AVSpeechUtterance(string: text)
    u.voice = v
    voice.speak(u)
    resolve(true)
  }
}
