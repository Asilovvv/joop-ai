import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// «Разбор недели» in the app: the owner reads the week's dialogues the AI answered and lost, and either writes how
/// the AI should have answered or marks the answer as fine.
List<Map<String, dynamic>> _dialogues() => [
      {
        'id': 71, 'at': '2026-11-12T08:05:00Z', 'channel': 'telegram', 'customer': 'Айбек', 'kyrgyz': false,
        'question': 'Сколько стоит отбеливание зубов?',
        'lines': [
          {'role': 'customer', 'text': 'Сколько стоит отбеливание зубов?'},
          {'role': 'ai', 'text': 'Отбеливание — от 5 000 сом. Записать вас на консультацию?'},
        ],
      },
      {
        'id': 72, 'at': '2026-11-11T12:40:00Z', 'channel': 'whatsapp', 'customer': '', 'kyrgyz': true,
        'question': 'Тиш агартуу канча турат?',
        'lines': [
          {'role': 'customer', 'text': 'Тиш агартуу канча турат?'},
          {'role': 'ai', 'text': '5 000 сомдон баштап.'},
        ],
      },
    ];

Future<void> _signIn(WidgetTester tester, FakeJoop server) async {
  SharedPreferences.setMockInitialValues({});
  tester.view.physicalSize = const Size(1080, 5200);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
      JoopApp(repository: server.repository(), customers: server.customers(), today: DateTime(2026, 11, 13)));
  await tester.pumpAndSettle();
  await tester.enterText(find.byKey(const Key('company')), 'aktish');
  await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
  await tester.tap(find.byKey(const Key('login')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('the owner teaches the AI from one dialogue and marks another as fine', (tester) async {
    final server = FakeJoop()..review.addAll(_dialogues());
    await _signIn(tester, server);
    expect(find.byKey(const Key('review-hint')), findsOneWidget);
    expect(find.text(S.current.reviewLine(2)), findsOneWidget); // «2 диалога: ИИ ответил, а клиент ушёл…»

    await tester.tap(find.byKey(const Key('review-open')));
    await tester.pumpAndSettle();
    expect(find.text('Отбеливание — от 5 000 сом. Записать вас на консультацию?', findRichText: true), findsNothing);
    expect(find.textContaining('Отбеливание — от 5 000 сом', findRichText: true), findsOneWidget); // «ИИ: …»
    // the Russian question is filled in; the Kyrgyz one sits in its own field and leaves the Russian wording to the owner
    expect(tester.widget<TextField>(find.byKey(const Key('review-question-71'))).controller!.text,
        'Сколько стоит отбеливание зубов?');
    expect(find.byKey(const Key('review-question-ky-71')), findsNothing);
    expect(tester.widget<TextField>(find.byKey(const Key('review-question-72'))).controller!.text, '');
    expect(tester.widget<TextField>(find.byKey(const Key('review-question-ky-72'))).controller!.text,
        'Тиш агартуу канча турат?');

    await tester.tap(find.byKey(const Key('review-teach-71'))); // no answer yet: nothing is sent
    await tester.pump();
    expect(find.text(S.current.reviewNeedBoth), findsOneWidget);
    expect(server.reviewed, isEmpty);

    await tester.enterText(find.byKey(const Key('review-answer-71')), 'Opalescence — 7 000 сом, занимает час.');
    await tester.tap(find.byKey(const Key('review-teach-71')));
    await tester.pumpAndSettle();
    expect(server.reviewed.single, {
      'id': 71, 'action': 'teach', 'question': 'Сколько стоит отбеливание зубов?', 'question_ky': '',
      'answer': 'Opalescence — 7 000 сом, занимает час.',
    });
    expect(find.text(S.current.reviewSaved), findsOneWidget);
    expect(find.byKey(const Key('review-71')), findsNothing); // read: gone from the list

    await tester.tap(find.byKey(const Key('review-ok-72')));
    await tester.pumpAndSettle();
    expect(server.reviewed.last, {'id': 72, 'action': 'ok'});
    expect(find.byKey(const Key('review-empty')), findsOneWidget);

    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('review-hint')), findsNothing); // nothing left to read: no card on «Сегодня»
  });

  testWidgets('no card while there is nothing to read, and none for a master', (tester) async {
    await _signIn(tester, FakeJoop());
    expect(find.byKey(const Key('ai-results')), findsOneWidget);
    expect(find.byKey(const Key('review-hint')), findsNothing);
  });

  testWidgets('a master never asks for the whole business\'s dialogues', (tester) async {
    final server = FakeJoop()
      ..role = 'master'
      ..review.addAll(_dialogues());
    await _signIn(tester, server); // the fake answers as a master's login
    expect(find.byKey(const Key('review-hint')), findsNothing);
    expect(server.calls.where((c) => c.contains('/api/mobile/review')), isEmpty);
  });
}
