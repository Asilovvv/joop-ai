import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// «Сегодня» is every business's home, as «Сводка» is in the panel: a café and a hotel see what waits for them and what
/// the AI did, not only a clinic.
Future<void> _signIn(WidgetTester tester, FakeJoop server, String company, DateTime today) async {
  SharedPreferences.setMockInitialValues({});
  tester.view.physicalSize = const Size(1080, 2400);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(JoopApp(repository: server.repository(), customers: server.customers(), today: today));
  await tester.pumpAndSettle();
  await tester.enterText(find.byKey(const Key('company')), company);
  await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
  await tester.tap(find.byKey(const Key('login')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('a café opens on its new orders and what the AI did', (tester) async {
    await _signIn(tester, FakeJoop(cafe: true), 'navat', DateTime(2026, 11, 13));
    expect(find.text('Новых заказов: 1'), findsOneWidget);
    expect(find.byKey(const Key('ai-results')), findsOneWidget); // before: a café never saw it in the app
    expect(find.byKey(const Key('new-booking')), findsNothing);
    await tester.tap(find.byKey(const Key('today-orders')));
    await tester.pumpAndSettle();
    expect(find.text('2 × Плов'), findsOneWidget); // the orders tab
  });

  testWidgets('a guest house opens on today\'s stays and books a guest who phoned from there', (tester) async {
    await _signIn(tester, FakeJoop(hotel: true), 'uyut', DateTime(2026, 11, 16));
    expect(find.text('Брони на сегодня: 1'), findsOneWidget); // 16–19 Nov; the 20th's is not today's
    expect(find.byKey(const Key('ai-results')), findsOneWidget);
    expect(find.byKey(const Key('new-stay')), findsOneWidget);
  });

  testWidgets('a list that failed to load shows «…», not «0», and pulling down loads it', (tester) async {
    final cafe = FakeJoop(cafe: true)..ordersFailures = 1;
    await _signIn(tester, cafe, 'navat', DateTime(2026, 11, 13));
    expect(find.text('Новых заказов: 0'), findsNothing); // an order waits: «0» would say otherwise
    expect(find.text('…'), findsOneWidget);
    await tester.fling(find.byType(ListView).first, const Offset(0, 400), 1000);
    await tester.pumpAndSettle();
    expect(find.text('Новых заказов: 1'), findsOneWidget);
  });
}
