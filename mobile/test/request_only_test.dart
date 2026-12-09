import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// A business whose customers only leave requests (a repair shop, an event agency) books no visits: «Сегодня» shows the
/// requests waiting for a call, and nothing offers to book a time that does not exist.
void main() {
  testWidgets('a business that takes requests sees them on «Сегодня», not empty bookings', (tester) async {
    SharedPreferences.setMockInitialValues({});
    tester.view.physicalSize = const Size(1080, 2400);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    final server = FakeJoop(repair: true);
    await tester.pumpWidget(
        JoopApp(repository: server.repository(), customers: server.customers(), today: DateTime(2026, 11, 13)));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('company')), 'remont');
    await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
    await tester.tap(find.byKey(const Key('login')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('today-requests')), findsOneWidget);
    expect(find.text(S.current.newLeads(1)), findsOneWidget);
    expect(find.byKey(const Key('today-count')), findsNothing); // «0 записей сегодня» would never change
    expect(find.text(S.current.nextVisit), findsNothing);
    expect(find.text(S.current.tomorrow), findsNothing);
    expect(find.byKey(const Key('new-booking')), findsNothing); // no times to book
    expect(find.text(S.current.navBookings), findsNothing); // no «Записи» tab
    expect(server.calls.where((c) => c.contains('/api/mobile/bookings')), isEmpty);
    expect(find.text(S.current.aiFigure('callbacks', 4)), findsOneWidget); // «4 заявки (перезвонить)», not «на запись»

    await tester.tap(find.byKey(const Key('today-requests')));
    await tester.pumpAndSettle();
    expect(find.text('Можно банкет на 40 человек?'), findsOneWidget); // the requests tab
  });
}
