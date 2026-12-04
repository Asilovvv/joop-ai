import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

// The line above every tab while customers do not get the AI's answers for a reason other than payment: the owner's
// switch in the panel, or the model failing for everyone (the summary's `ai`, as the panel's first chip says it).

Future<void> _home(WidgetTester tester, FakeJoop server, {String company = 'aktish'}) async {
  tester.view.physicalSize = const Size(1080, 2340);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(JoopApp(repository: server.repository(), customers: server.customers(), today: DateTime(2026, 11, 13)));
  await tester.pumpAndSettle();
  await tester.enterText(find.byKey(const Key('company')), company);
  await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
  await tester.tap(find.byKey(const Key('login')));
  await tester.pumpAndSettle();
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
    S.current = S.ru;
  });
  tearDown(() => S.current = S.ru);

  testWidgets('the AI answers: nothing to say', (tester) async {
    await _home(tester, FakeJoop());
    expect(find.byKey(const Key('ai-down')), findsNothing);
    expect(find.byKey(const Key('ai-off')), findsNothing);
  });

  testWidgets('the model fails for everyone: answer the customers yourself, on every tab', (tester) async {
    await _home(tester, FakeJoop()..aiState = 'down');
    expect(find.byKey(const Key('ai-down')), findsOneWidget);
    expect(find.textContaining('Ответьте на них сами'), findsOneWidget);
    await tester.tap(find.text('Записи'));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('ai-down')), findsOneWidget);
  });

  testWidgets('a cafe without «Сегодня» sees it above «Заявки»', (tester) async {
    await _home(tester, FakeJoop(cafe: true)..aiState = 'down', company: 'navat');
    await tester.tap(find.text('Заявки'));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('ai-down')), findsOneWidget);
  });

  testWidgets('the owner switched the AI off', (tester) async {
    await _home(tester, FakeJoop()..aiState = 'off');
    expect(find.byKey(const Key('ai-off')), findsOneWidget);
    expect(find.text('ИИ выключен в настройках: клиентам сейчас отвечаете вы.'), findsOneWidget);
  });

  testWidgets('stopped for payment: the period line says it, once', (tester) async {
    await _home(
        tester,
        FakeJoop()
          ..aiState = 'stopped'
          ..period = {
            'level': 'error',
            'text': 'ИИ не отвечает клиентам с 19.11: пробный период закончился. Оплатите подписку.',
            'pay_url': 'https://joop.test/panel/billing',
            'ask_owner': false,
          });
    expect(find.byKey(const Key('period-error')), findsOneWidget);
    expect(find.byKey(const Key('ai-stopped')), findsNothing);
  });

  testWidgets('in Kyrgyz', (tester) async {
    SharedPreferences.setMockInitialValues({'joop_language': 'ky'});
    await _home(tester, FakeJoop()..aiState = 'down');
    expect(find.byKey(const Key('ai-down')), findsOneWidget);
    expect(find.textContaining('ИИ кайтканча өзүңүз жооп бериңиз'), findsOneWidget);
  });

  testWidgets('a server without its model key: says so, not «сбой»', (tester) async {
    await _home(tester, FakeJoop()..aiState = 'nokey');
    expect(find.byKey(const Key('ai-nokey')), findsOneWidget);
    expect(find.textContaining('нет ключа модели ИИ'), findsOneWidget);
    expect(find.textContaining('сбой'), findsNothing);
  });
}
