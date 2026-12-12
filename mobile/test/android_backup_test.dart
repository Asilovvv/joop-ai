import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// What the app keeps on the phone stays on the phone: the sign-in token (30 days of access to a business's customers
/// and bookings), the visitor token and the customer's chats are not copied into a cloud backup or onto another phone.
/// The Android build reads this from the manifest; these tests keep the three settings and the rules file together.
void main() {
  final manifest = File('android/app/src/main/AndroidManifest.xml').readAsStringSync();
  final rules = File('android/app/src/main/res/xml/data_extraction_rules.xml');

  test('the Android app is left out of backups on every Android version', () {
    expect(manifest, contains('android:allowBackup="false"')); // Android 11 and older, and adb backup
    expect(manifest, contains('android:fullBackupContent="false"'));
    expect(manifest, contains('android:dataExtractionRules="@xml/data_extraction_rules"')); // Android 12 and newer
    expect(manifest, isNot(contains('android:allowBackup="true"')));
  });

  test('neither a cloud backup nor a move to a new phone takes the saved sign-in', () {
    expect(rules.existsSync(), isTrue);
    final text = rules.readAsStringSync();
    for (final way in ['cloud-backup', 'device-transfer']) {
      final part = RegExp('<$way>(.*?)</$way>', dotAll: true).firstMatch(text)?.group(1);
      expect(part, isNotNull, reason: way);
      // shared_preferences is where the token lives; the rest is left out too, so a later file is covered
      for (final domain in ['sharedpref', 'file', 'database', 'root', 'external']) {
        expect(part, contains('<exclude domain="$domain" path="."/>'), reason: '$way: $domain');
      }
      expect(part, isNot(contains('<include')), reason: way);
    }
  });
}
