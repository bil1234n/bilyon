require "json"
package = JSON.parse(File.read(File.join(__dir__, "package.json")))

Pod::Spec.new do |s|
  s.name         = "bilyon-native"
  s.version      = package["version"]
  s.summary      = package["description"]
  s.homepage     = "https://bilyon.app"
  s.license      = "UNLICENSED"
  s.authors      = { "Bilyon" => "eng@bilyon.app" }
  s.platforms    = { :ios => "15.1" }
  s.source       = { :path => "." }
  s.source_files = "ios/**/*.{h,m,mm,swift}"
  s.swift_version = "5.9"
  s.resources    = "assets/fonts/*.ttf"
  s.frameworks   = "Security", "LocalAuthentication", "CoreMotion", "CryptoKit", "CoreNFC", "CoreBluetooth", "CoreLocation",
                   "AVFoundation"
  install_modules_dependencies(s)
end
