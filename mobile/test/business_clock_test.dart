import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/clock.dart';
import 'package:joop_mobile/data/models.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// The app writes times in the business's zone, as the panel does: a phone on Moscow time (three hours behind
/// Bishkek) shows a Bishkek café's chat of 12:00 as «12:00» today, not as the phone's hour or another day.
void main() {
  tearDown(() {
    BusinessClock.phone = DateTime.now;
    BusinessClock.reset();
  });

  test('a time comes in its local twin; an older server\'s UTC time in the phone\'s zone, as before', () {
    expect(localTime({'at': '2026-11-13T06:00:00Z', 'at_local': '2026-11-13T12:00:00'}, 'at'), DateTime(2026, 11, 13, 12));
    expect(localTime({'at': '2026-11-13T06:00:00Z'}, 'at'), DateTime.utc(2026, 11, 13, 6).toLocal());
    expect(localTime({'at': null, 'at_local': null}, 'at'), isNull);
  });

  test("the account sets the business's clock, and «сегодня» follows it, not the phone's", () {
    BusinessClock.phone = () => DateTime(2026, 11, 13, 22, 30); // Moscow: 22:30 on the 13th
    expect(BusinessClock.today(), DateTime(2026, 11, 13));
    Account.fromJson({
      'business': {'name': 'Нават', 'slug': 'navat'}, 'who': 'Владелец', 'role': 'owner',
      'now_local': '2026-11-14T01:30:00', // Bishkek: already the 14th
    });
    expect(BusinessClock.today(), DateTime(2026, 11, 14));
    expect(BusinessClock.isToday(DateTime(2026, 11, 14, 0, 5)), isTrue);
    expect(BusinessClock.isToday(DateTime(2026, 11, 13, 23, 50)), isFalse);
    BusinessClock.reset(); // signed out: the phone's clock again
    expect(BusinessClock.today(), DateTime(2026, 11, 13));
  });

  test("the phone's own zone moving (summer time, a flight) does not move the business's clock", () {
    // Meaningful with the phone in a zone with summer time: TZ=Europe/Berlin flutter test test/business_clock_test.dart
    // (it changed on 29 Mar 2026). Bishkek keeps UTC+6 all year.
    var phoneUtc = DateTime.utc(2026, 3, 28, 17, 0); // Sat 28 Mar: Bishkek 23:00, Berlin 18:00 (winter time)
    BusinessClock.phone = () => phoneUtc.toLocal();
    BusinessClock.learn(DateTime.parse('2026-03-28T23:00:00'));
    expect(BusinessClock.now(), DateTime(2026, 3, 28, 23));
    phoneUtc = DateTime.utc(2026, 3, 29, 17, 30); // a day later, the app still open; Berlin is on summer time now
    expect(BusinessClock.now(), DateTime(2026, 3, 29, 23, 30));
    expect(BusinessClock.today(), DateTime(2026, 3, 29));
    expect(BusinessClock.isToday(DateTime.parse('2026-03-29T23:10:00')), isTrue);
  });

  test('a phone a few minutes off or a slow answer does not shift the hour', () {
    BusinessClock.phone = () => DateTime.utc(2026, 11, 13, 6, 3, 40); // the phone runs 3 min 40 s fast
    BusinessClock.learn(DateTime.parse('2026-11-13T12:00:00')); // Bishkek, UTC+6
    BusinessClock.phone = () => DateTime.utc(2026, 11, 13, 17, 59);
    expect(BusinessClock.now(), DateTime(2026, 11, 13, 23, 59)); // the phone's UTC time, moved by six hours exactly
  });

  testWidgets("a phone in another zone shows the chats' and messages' hours of the business", (tester) async {
    SharedPreferences.setMockInitialValues({});
    tester.view.physicalSize = const Size(1080, 2340);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    BusinessClock.phone = () => DateTime(2026, 11, 13, 9, 30); // the phone, on Moscow time
    final server = FakeJoop(cafe: true)..nowLocal = '2026-11-13T12:30:00'; // the café, in Bishkek
    server.chats[0]['last_message_at_local'] = '2026-11-13T12:00:05';
    server.chats[1]['last_message_at_local'] = '2026-11-12T15:00:00';
    final dialogue = server.dialogues[70]!;
    dialogue['ai_paused'] = true;
    dialogue['ai_paused_until'] = '2026-11-13T18:30:00Z';
    dialogue['ai_paused_until_local'] = '2026-11-14T00:30:00'; // past midnight in Bishkek: tomorrow
    for (final m in dialogue['messages'] as List) {
      m['created_at_local'] = (m['id'] == 1) ? '2026-11-13T12:00:00' : '2026-11-13T12:00:05';
    }
    await tester.pumpWidget(JoopApp(repository: server.repository(), customers: server.customers()));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('company')), 'navat');
    await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
    await tester.tap(find.byKey(const Key('login')));
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const Key('open-chats')));
    await tester.pumpAndSettle();
    expect(find.descendant(of: find.byKey(const Key('chat-70')), matching: find.text('12:00')), findsOneWidget);
    expect(find.descendant(of: find.byKey(const Key('chat-71')), matching: find.text('12 ноя')), findsOneWidget);

    await tester.tap(find.byKey(const Key('chat-70')));
    await tester.pumpAndSettle();
    expect(find.textContaining('· 12:00'), findsNWidgets(2));
    expect(find.textContaining('сб, 14 ноя, 00:30'), findsOneWidget);
  });
}
