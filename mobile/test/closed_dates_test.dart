import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// Нерабочие дни from the phone: the owner closes the New Year holidays in «Контакты и часы».
Future<void> _openContacts(WidgetTester tester, FakeJoop server) async {
  SharedPreferences.setMockInitialValues({});
  tester.view.physicalSize = const Size(1080, 4200);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(JoopApp(repository: server.repository(), customers: server.customers(), today: DateTime(2026, 11, 13)));
  await tester.pumpAndSettle();
  await tester.enterText(find.byKey(const Key('company')), 'aktish');
  await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
  await tester.tap(find.byKey(const Key('login')));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const Key('app-menu')));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const Key('menu-setup')));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const Key('open-contacts')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('closed dates are sent and bookings on them are named', (tester) async {
    final server = FakeJoop()..closedBooked = 2;
    await _openContacts(tester, server);
    await tester.enterText(find.byKey(const Key('closed-dates')), '31.12–02.01');
    await tester.tap(find.byKey(const Key('contacts-save')));
    await tester.pumpAndSettle();
    expect(server.contacts['closed_dates'], '31.12–02.01');
    expect(find.textContaining('уже есть 2 записи'), findsOneWidget);
  });
}
