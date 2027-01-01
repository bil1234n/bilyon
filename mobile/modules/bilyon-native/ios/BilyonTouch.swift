import CoreBluetooth
import CoreNFC
import Foundation
import React

/// Touch to pay on an iPhone: carries packets between two phones and nothing more. Who is paid, how much, and every
/// signature are decided in src/touch.
///
/// An iPhone can read an Android phone over NFC (the Android phone acts as a card). It may not act as a card itself in
/// Ethiopia, so when an iPhone is the one being paid, or when two iPhones touch, the packets go over Bluetooth. The
/// services and packet sizes match touch/Bluetooth.kt and touch/TouchCardService.kt.
@objc(BilyonTouch)
final class BilyonTouch: RCTEventEmitter {
  private static let service = CBUUID(string: "42494C59-4F4E-4001-8000-746F75636821")
  private static let toPayee = CBUUID(string: "42494C59-4F4E-4002-8000-746F75636821")
  private static let toPayer = CBUUID(string: "42494C59-4F4E-4003-8000-746F75636821")
  private static let nfcFrame = 240
  /// Signal lost on the way at about 10 to 15 cm.
  private static let touchingLoss = 46
  private static let assumedPower = 4

  override static func requiresMainQueueSetup() -> Bool { true }
  override func supportedEvents() -> [String]! {
    ["BilyonTouchFrame", "BilyonTouchContact", "BilyonTouchLink", "BilyonTouchGone"]
  }

  private var hasListeners = false
  override func startObserving() { hasListeners = true }
  override func stopObserving() { hasListeners = false }

  private func tell(_ name: String, _ body: [String: Any]) {
    if hasListeners { sendEvent(withName: name, body: body) }
  }

  private var count = 0
  private func nextId(_ kind: String) -> String {
    count += 1
    return "\(kind)-\(count)"
  }

  // Being paid
  private var peripheral: CBPeripheralManager?
  private var answerCharacteristic: CBMutableCharacteristic?
  private var listening = false
  private var waiting: [String: (Data) -> Void] = [:]
  private var unsent: [(Data, CBCentral)] = []

  // Paying
  private var central: CBCentralManager?
  private var seeking = false
  private var nfc: NFCTagReaderSession?
  private var nfcLink: (id: String, tag: NFCISO7816Tag)?
  private var ble: BleLink?
  private var near: [UUID: Int] = [:]

  @objc func availability(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    let auth = CBManager.authorization
    let denied = auth == .denied || auth == .restricted
    let off = central?.state == .poweredOff || peripheral?.state == .poweredOff
    let canRead = NFCTagReaderSession.readingAvailable
    resolve(["nfcAnswer": false, "nfcRead": canRead, "bluetooth": !denied && !off,
             "problem": denied ? "permission" : off ? "bluetooth_off" : NSNull()] as [String: Any])
  }

  // MARK: - Being paid (Bluetooth)

  @objc func startListening(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    listening = true
    if peripheral == nil { peripheral = CBPeripheralManager(delegate: self, queue: .main) } else { advertise() }
    resolve(true)
  }

  @objc func stopListening(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    listening = false
    peripheral?.stopAdvertising()
    peripheral?.removeAllServices()
    answerCharacteristic = nil
    waiting = [:]
    unsent = []
    resolve(true)
  }

  private func advertise() {
    guard listening, let p = peripheral, p.state == .poweredOn, answerCharacteristic == nil else { return }
    let answer = CBMutableCharacteristic(type: Self.toPayer, properties: .notify, value: nil, permissions: .readable)
    let ask = CBMutableCharacteristic(type: Self.toPayee, properties: .write, value: nil, permissions: .writeable)
    let s = CBMutableService(type: Self.service, primary: true)
    s.characteristics = [ask, answer]
    answerCharacteristic = answer
    p.add(s)
    p.startAdvertising([CBAdvertisementDataServiceUUIDsKey: [Self.service]])
  }

  @objc func reply(_ exchange: String, data: String) {
    waiting.removeValue(forKey: exchange)?(fromB64u(data) ?? Data())
  }

  private func push(_ packet: Data, to phone: CBCentral) {
    guard let c = answerCharacteristic, let p = peripheral else { return }
    if !p.updateValue(packet, for: c, onSubscribedCentrals: [phone]) { unsent.append((packet, phone)) }
  }

  // MARK: - Paying

  @objc func startSeeking(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    seeking = true
    if central == nil { central = CBCentralManager(delegate: self, queue: .main) } else { scan() }
    openNfc()
    resolve(true)
  }

  @objc func stopSeeking(_ resolve: @escaping RCTPromiseResolveBlock, rejecter reject: @escaping RCTPromiseRejectBlock) {
    seeking = false
    central?.stopScan()
    ble?.close()
    nfcLink = nil
    nfc?.invalidate()
    nfc = nil
    resolve(true)
  }

  private func openNfc() {
    guard NFCTagReaderSession.readingAvailable, nfc == nil else { return }
    let s = NFCTagReaderSession(pollingOption: .iso14443, delegate: self, queue: .main)
    s?.alertMessage = "Hold the top of your iPhone to the other phone"
    nfc = s
    s?.begin()
  }

  private func scan() {
    guard seeking, ble == nil, let c = central, c.state == .poweredOn else { return }
    near = [:]
    c.scanForPeripherals(withServices: [Self.service], options: [CBCentralManagerScanOptionAllowDuplicatesKey: true])
  }

  @objc func transceive(_ link: String, data: String, resolver resolve: @escaping RCTPromiseResolveBlock,
                        rejecter reject: @escaping RCTPromiseRejectBlock) {
    guard let frame = fromB64u(data) else { return reject("PARTED", "Bad packet", nil) }
    if let n = nfcLink, n.id == link {
      let apdu = NFCISO7816APDU(instructionClass: 0x80, instructionCode: 0x10, p1Parameter: 0, p2Parameter: 0,
                                data: frame, expectedResponseLength: 256)
      n.tag.sendCommand(apdu: apdu) { [weak self] answer, sw1, sw2, error in
        DispatchQueue.main.async {
          if error == nil, sw1 == 0x90, sw2 == 0 { return resolve(b64u(answer)) }
          self?.lostNfc()
          reject("PARTED", "The phones moved apart", error)
        }
      }
    } else if let b = ble, b.id == link {
      b.send(frame) { answer in
        if let answer { resolve(b64u(answer)) } else { reject("PARTED", "The phones moved apart", nil) }
      }
    } else {
      reject("PARTED", "The phones moved apart", nil)
    }
  }

  private func lostNfc() {
    guard let n = nfcLink else { return }
    nfcLink = nil
    tell("BilyonTouchGone", ["link": n.id])
    if seeking { nfc?.restartPolling() }
  }

  @objc func closeLink(_ link: String) {
    if nfcLink?.id == link {
      nfcLink = nil
      nfc?.alertMessage = "Done"
      nfc?.invalidate()
      nfc = nil
    } else if ble?.id == link {
      ble?.close()
    }
  }

  fileprivate func bleEnded(_ link: BleLink) {
    guard ble === link else { return }
    ble = nil
    central?.cancelPeripheralConnection(link.peripheral)
    tell("BilyonTouchGone", ["link": link.id])
    scan()
  }

  fileprivate func bleReady(_ link: BleLink) {
    tell("BilyonTouchLink", ["link": link.id, "medium": "ble", "frameSize": link.frameSize])
  }
}

// MARK: - NFC

extension BilyonTouch: NFCTagReaderSessionDelegate {
  func tagReaderSessionDidBecomeActive(_ session: NFCTagReaderSession) {}

  /// Closed by the person, after a minute, or because this build has no NFC entitlement. Bluetooth keeps looking.
  func tagReaderSession(_ session: NFCTagReaderSession, didInvalidateWithError error: Error) {
    if nfc === session { nfc = nil }
    if let n = nfcLink {
      nfcLink = nil
      tell("BilyonTouchGone", ["link": n.id])
    }
  }

  func tagReaderSession(_ session: NFCTagReaderSession, didDetect tags: [NFCTag]) {
    // iOS has already selected the card number listed in Info.plist; anything else isn't a Bilyon phone.
    guard case let .iso7816(tag)? = tags.first, tag.initialSelectedAID == "F042494C594F4E31" else {
      return session.restartPolling()
    }
    session.connect(to: tags[0]) { [weak self] error in
      DispatchQueue.main.async {
        guard let self, error == nil else { return session.restartPolling() }
        let id = self.nextId("nfc")
        self.nfcLink = (id, tag)
        self.tell("BilyonTouchLink", ["link": id, "medium": "nfc", "frameSize": Self.nfcFrame])
      }
    }
  }
}

// MARK: - Bluetooth, being paid

extension BilyonTouch: CBPeripheralManagerDelegate {
  func peripheralManagerDidUpdateState(_ p: CBPeripheralManager) { advertise() }

  func peripheralManager(_ p: CBPeripheralManager, central phone: CBCentral, didSubscribeTo c: CBCharacteristic) {
    p.setDesiredConnectionLatency(.low, for: phone)
    tell("BilyonTouchContact", ["link": "ble-\(phone.identifier)", "touching": true])
  }

  func peripheralManager(_ p: CBPeripheralManager, central phone: CBCentral, didUnsubscribeFrom c: CBCharacteristic) {
    tell("BilyonTouchContact", ["link": "ble-\(phone.identifier)", "touching": false])
  }

  func peripheralManager(_ p: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
    guard let first = requests.first else { return }
    for r in requests {
      guard r.characteristic.uuid == Self.toPayee, r.offset == 0, let frame = r.value else { continue }
      let exchange = nextId("x")
      let phone = r.central
      waiting[exchange] = { [weak self] packet in
        if !packet.isEmpty { self?.push(packet, to: phone) }
      }
      tell("BilyonTouchFrame", ["link": "ble-\(phone.identifier)", "exchange": exchange, "data": b64u(frame),
                                "frameSize": min(phone.maximumUpdateValueLength, 512)])
    }
    p.respond(to: first, withResult: .success)
  }

  func peripheralManagerIsReady(toUpdateSubscribers p: CBPeripheralManager) {
    let later = unsent
    unsent = []
    later.forEach { push($0.0, to: $0.1) }
  }
}

// MARK: - Bluetooth, paying

extension BilyonTouch: CBCentralManagerDelegate {
  func centralManagerDidUpdateState(_ c: CBCentralManager) { scan() }

  func centralManager(_ c: CBCentralManager, didDiscover p: CBPeripheral, advertisementData: [String: Any], rssi: NSNumber) {
    guard ble == nil, rssi.intValue < 0 else { return }
    let sent = (advertisementData[CBAdvertisementDataTxPowerLevelKey] as? NSNumber)?.intValue ?? Self.assumedPower
    let hits = sent - rssi.intValue <= Self.touchingLoss ? (near[p.identifier] ?? 0) + 1 : 0
    near[p.identifier] = hits
    guard hits >= 3 else { return }
    c.stopScan()
    let link = BleLink(id: nextId("ble"), peripheral: p, owner: self)
    ble = link
    c.connect(p)
    DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [weak link] in link?.giveUpUnlessReady() }
  }

  func centralManager(_ c: CBCentralManager, didConnect p: CBPeripheral) { ble?.discover(Self.service) }
  func centralManager(_ c: CBCentralManager, didFailToConnect p: CBPeripheral, error: Error?) { ble?.close() }
  func centralManager(_ c: CBCentralManager, didDisconnectPeripheral p: CBPeripheral, error: Error?) { ble?.close() }
}

/// The payer's end of a Bluetooth link: one packet out, one packet back.
private final class BleLink: NSObject, CBPeripheralDelegate {
  let id: String
  let peripheral: CBPeripheral
  private(set) var frameSize = 20
  private weak var owner: BilyonTouch?
  private var ask: CBCharacteristic?
  private var ready = false
  private var over = false
  private var pending: ((Data?) -> Void)?
  private var turn = 0

  init(id: String, peripheral: CBPeripheral, owner: BilyonTouch) {
    self.id = id
    self.peripheral = peripheral
    self.owner = owner
    super.init()
    peripheral.delegate = self
  }

  func discover(_ service: CBUUID) { peripheral.discoverServices([service]) }

  func peripheral(_ p: CBPeripheral, didDiscoverServices error: Error?) {
    guard let s = p.services?.first else { return close() }
    p.discoverCharacteristics(nil, for: s)
  }

  func peripheral(_ p: CBPeripheral, didDiscoverCharacteristicsFor s: CBService, error: Error?) {
    guard let all = s.characteristics, let answer = all.first(where: { $0.properties.contains(.notify) }),
          let ask = all.first(where: { $0.properties.contains(.write) }) else { return close() }
    self.ask = ask
    p.setNotifyValue(true, for: answer)
  }

  func peripheral(_ p: CBPeripheral, didUpdateNotificationStateFor c: CBCharacteristic, error: Error?) {
    guard error == nil, c.isNotifying else { return close() }
    // One packet per write: the length for writes without response is the real packet size.
    frameSize = min(p.maximumWriteValueLength(for: .withoutResponse), 512)
    ready = true
    owner?.bleReady(self)
  }

  func peripheral(_ p: CBPeripheral, didUpdateValueFor c: CBCharacteristic, error: Error?) { answer(c.value) }

  private func answer(_ d: Data?) {
    let p = pending
    pending = nil
    p?(d)
  }

  func send(_ frame: Data, then: @escaping (Data?) -> Void) {
    guard ready, !over, let ask, pending == nil else { return then(nil) }
    pending = then
    turn += 1
    let mine = turn
    peripheral.writeValue(frame, for: ask, type: .withResponse)
    DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [weak self] in
      if let self, self.turn == mine, self.pending != nil { self.close() }
    }
  }

  func giveUpUnlessReady() { if !ready { close() } }

  func close() {
    guard !over else { return }
    over = true
    answer(nil)
    owner?.bleEnded(self)
  }
}
