/// The business's wall clock. The app writes times as the panel does, in the business's own zone, whatever zone the
/// phone is in: an owner abroad, or a phone left on Moscow time, sees the hours the panel and the customers see.
///
/// The server sends every UTC time with its `*_local` twin (that zone, no offset) and the account its `now_local`;
/// [learn] keeps the business's offset from UTC, and [now] and [today] are the phone's UTC clock moved by it. So a
/// phone whose own zone changes meanwhile (summer time, a flight) does not move the business's clock. Before the first
/// account, or from a server too old to send `now_local`, they are the phone's own.
class BusinessClock {
  BusinessClock._();

  /// The phone's clock; a test puts its own here.
  static DateTime Function() phone = DateTime.now;

  static Duration? _offset;

  /// [businessNow]: the business's wall clock as the server read it a moment ago. Its offset from the phone's UTC time
  /// is rounded to whole quarter-hours, as zones are: the request's seconds and a phone a few minutes off are not.
  static void learn(DateTime businessNow) {
    final wall = DateTime.utc(businessNow.year, businessNow.month, businessNow.day, businessNow.hour, businessNow.minute,
        businessNow.second);
    final minutes = wall.difference(phone().toUtc()).inSeconds / 60;
    _offset = Duration(minutes: (minutes / 15).round() * 15);
  }

  /// Forgets the business: the phone's clock again (signing out, tests).
  static void reset() => _offset = null;

  /// The business's wall clock now, without a zone, as the server's `*_local` times are read.
  static DateTime now() {
    final offset = _offset;
    if (offset == null) return phone();
    final w = phone().toUtc().add(offset);
    return DateTime(w.year, w.month, w.day, w.hour, w.minute, w.second, w.millisecond);
  }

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
