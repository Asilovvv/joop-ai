import 'package:flutter/services.dart';

/// The phone's browser and dialer, for the few things the app hands over: the billing page, a WhatsApp chat with a
/// customer, a customer's number to call. A tiny channel to the Android activity (MainActivity.kt) instead of a
/// package: two calls, nothing else to keep up to date.
class Browser {
  const Browser();

  static const _channel = MethodChannel('kg.joop/browser');

  /// True when the browser opened the address; false when it could not (no browser, another platform, a test).
  Future<bool> open(String url) => _call('open', url);

  /// True when the dialer opened with [number] ready to call (the owner presses call); false when it could not.
  Future<bool> dial(String number) => _call('dial', number);

  Future<bool> _call(String method, String argument) async {
    try {
      return await _channel.invokeMethod<bool>(method, argument) ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }
}
