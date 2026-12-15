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

  testWidgets('an answer typed in one card is still there after a look at the others', (tester) async {
    // five dialogues on a small phone: the first card leaves the screen, and the list used to drop what was typed in it
    final server = FakeJoop()
      ..review.addAll([
        for (var n = 1; n <= 5; n++)
          {
            'id': n, 'at': '2026-11-12T08:0$n:00Z', 'channel': 'telegram', 'customer': 'Клиент $n', 'kyrgyz': false,
            'question': 'Вопрос номер $n?',
            'lines': [
              {'role': 'customer', 'text': 'Вопрос номер $n?'},
              {'role': 'ai', 'text': 'Ответ ИИ номер $n.'},
            ],
          },
      ]);
    await _signIn(tester, server);
    await tester.tap(find.byKey(const Key('review-open')));
    await tester.pumpAndSettle();
    tester.view.physicalSize = const Size(1080, 1920); // 360 x 640
    await tester.pumpAndSettle();
    // the list's own scrollable: each text field has one of its own too
    final list = find.descendant(of: find.byType(ListView).last, matching: find.byType(Scrollable)).first;

    await tester.enterText(find.byKey(const Key('review-answer-1')), 'Первый ответ, ещё не сохранён');
    await tester.scrollUntilVisible(find.byKey(const Key('review-answer-2')), 200, scrollable: list);
    await tester.enterText(find.byKey(const Key('review-answer-2')), 'Второй ответ'); // the cursor leaves the first card
    await tester.scrollUntilVisible(find.byKey(const Key('review-ok-5')), 300, scrollable: list);
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('review-answer-1')).hitTestable(), findsNothing); // the first card is off the screen
    await tester.drag(find.byType(ListView).last, const Offset(0, 6000)); // back to the top
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('review-answer-1')).hitTestable(), findsOneWidget);

    // the second card is below the screen now: kept, though not drawn
    String typed(int n) =>
        tester.widget<TextField>(find.byKey(Key('review-answer-$n'), skipOffstage: false)).controller!.text;
    expect(typed(1), 'Первый ответ, ещё не сохранён');
    expect(typed(2), 'Второй ответ');
    // and it is what gets saved
    await tester.ensureVisible(find.byKey(const Key('review-teach-1')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('review-teach-1')));
    await tester.pumpAndSettle();
    expect(server.reviewed.single, containsPair('answer', 'Первый ответ, ещё не сохранён'));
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
