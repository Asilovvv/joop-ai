/// A customer's number as the dialer and WhatsApp take it.
///
/// Numbers come from the server normalized (+996…, +7…); one typed by hand may still be local (0555 123 456), which in
/// Kyrgyzstan is +996 without the 0.
String _digits(String phone) => phone.replaceAll(RegExp(r'\D'), '');

String _international(String phone) {
  final digits = _digits(phone);
  return digits.startsWith('0') && digits.length == 10 ? '996${digits.substring(1)}' : digits;
}

/// The number for the dialer: +996555123456; empty when there is nothing to call.
String dialNumber(String phone) {
  final digits = _international(phone);
  if (digits.length < 5 || digits.length > 15) return '';
  return digits.length >= 10 ? '+$digits' : digits; // a short local number stays as typed
}

/// A WhatsApp chat with the customer (https://wa.me/996555123456), with [text] ready to send; null for a number
/// WhatsApp cannot take (too short for an international one).
String? whatsAppUrl(String phone, {String text = ''}) {
  final digits = _international(phone);
  if (digits.length < 10 || digits.length > 15) return null;
  return 'https://wa.me/$digits${text.isEmpty ? '' : '?text=${Uri.encodeComponent(text)}'}';
}
