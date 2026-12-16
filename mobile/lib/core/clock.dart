/// The business's wall clock. The app writes times as the panel does, in the business's own zone, whatever zone the
/// phone is in: an owner abroad, or a phone left on Moscow time, sees the hours the panel and the customers see.
///
/// The server sends every UTC time with its `*_local` twin (that zone, no offset) and the account its `now_local`;
/// [learn] keeps the difference between that and the phone's clock, and [now] and [today] follow it. Before the first
/// account, or from a server too old to send `now_local`, they are the phone's own.
class BusinessClock {
  BusinessClock._();

  /// The phone's clock; a test puts its own here.
  static DateTime Function() phone = DateTime.now;

  static Duration _skew = Duration.zero;

  /// [businessNow]: the business's wall clock as the server read it a moment ago.
  static void learn(DateTime businessNow) => _skew = businessNow.difference(phone());

  /// Forgets the business: the phone's clock again (signing out, tests).
  static void reset() => _skew = Duration.zero;

  static DateTime now() => phone().add(_skew);

  static DateTime today() {
    final n = now();
    return DateTime(n.year, n.month, n.day);
  }

  static bool isToday(DateTime d) {
    final n = now();
    return d.year == n.year && d.month == n.month && d.day == n.day;
  }
}

/// A time from the server in the business's zone: its `<key>_local` twin, or for an older server the UTC time turned
/// into the phone's zone, as before.
DateTime? localTime(Map json, String key) {
  final local = json['${key}_local'];
  if (local is String) return DateTime.parse(local);
  final utc = json[key];
  return utc is String ? DateTime.parse(utc).toLocal() : null;
}
