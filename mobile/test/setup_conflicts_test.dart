import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// «Запуск» shows the contradictions the server found in what the AI is told (joop/conflicts.py).
Future<void> _openSetup(WidgetTester tester, FakeJoop server) async {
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
}

void main() {
  testWidgets('a conflict is shown with where to fix it', (tester) async {
    final server = FakeJoop()
      ..conflicts = [
        {'text': 'В тексте часов «Ежедневно 10:00–20:00» — без выходных, а выходные отмечены: Вс.', 'panel': 'https://joop.test/panel/settings'},
      ];
    await _openSetup(tester, server);
    expect(find.byKey(const Key('setup-conflicts')), findsOneWidget);
    expect(find.text('ИИ получает противоречивые сведения: 1'), findsOneWidget);
    expect(find.textContaining('без выходных, а выходные отмечены: Вс'), findsOneWidget);
    expect(find.text('Готово 0 из 6'), findsOneWidget); // not a launch step
  });

  testWidgets('no card without conflicts', (tester) async {
    await _openSetup(tester, FakeJoop());
    expect(find.byKey(const Key('setup-conflicts')), findsNothing);
  });
}
