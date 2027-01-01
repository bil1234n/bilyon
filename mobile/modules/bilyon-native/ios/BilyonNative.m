#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>

@interface RCT_EXTERN_MODULE(BilyonSecureKey, NSObject)
RCT_EXTERN_METHOD(isHardwareBacked:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(keyLevel:(NSString *)alias resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(generateKey:(NSString *)alias userAuth:(BOOL)userAuth resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(getPublicKey:(NSString *)alias resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(sign:(NSString *)alias messageB64u:(NSString *)messageB64u reason:(NSString *)reason resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(authorize:(NSString *)alias reason:(NSString *)reason resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(signAuthorized:(NSString *)handle messageB64u:(NSString *)messageB64u resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(discardAuthorized:(NSString *)handle resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(mac:(NSString *)alias messageB64u:(NSString *)messageB64u resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(deleteKey:(NSString *)alias resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
@end

@interface RCT_EXTERN_MODULE(BilyonCurve, NSObject)
RCT_EXTERN__BLOCKING_SYNCHRONOUS_METHOD(verify:(NSString *)publicKey message:(NSString *)message signature:(NSString *)signature)
RCT_EXTERN__BLOCKING_SYNCHRONOUS_METHOD(openExchange)
RCT_EXTERN__BLOCKING_SYNCHRONOUS_METHOD(agree:(NSString *)id theirs:(NSString *)theirs)
RCT_EXTERN__BLOCKING_SYNCHRONOUS_METHOD(random:(nonnull NSNumber *)n)
@end

@interface RCT_EXTERN_MODULE(BilyonVault, NSObject)
RCT_EXTERN_METHOD(getItem:(NSString *)name resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(setItem:(NSString *)name value:(NSString *)value resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(removeItem:(NSString *)name resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
@end

@interface RCT_EXTERN_MODULE(BilyonGuard, NSObject)
RCT_EXTERN_METHOD(signals:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(protectScreen:(BOOL)on)
@end

@interface RCT_EXTERN_MODULE(BilyonVoice, NSObject)
RCT_EXTERN_METHOD(speak:(NSString *)text language:(NSString *)language resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
@end

@interface RCT_EXTERN_MODULE(BilyonPlace, NSObject)
RCT_EXTERN_METHOD(current:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
@end

@interface RCT_EXTERN_MODULE(BilyonTouch, RCTEventEmitter)
RCT_EXTERN_METHOD(availability:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(startListening:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(stopListening:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(reply:(NSString *)exchange data:(NSString *)data)
RCT_EXTERN_METHOD(startSeeking:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(stopSeeking:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(transceive:(NSString *)link data:(NSString *)data resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(closeLink:(NSString *)link)

// NFC, Bluetooth and the state between them all live on the main queue.
- (dispatch_queue_t)methodQueue {
  return dispatch_get_main_queue();
}
@end

@interface RCT_EXTERN_MODULE(BilyonMotion, RCTEventEmitter)
RCT_EXTERN_METHOD(start:(nonnull NSNumber *)hz resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
RCT_EXTERN_METHOD(stop:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject)
@end
