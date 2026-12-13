import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// A business straight after sign-up has only the example's people, and nobody is booked to an example. «Записать»
/// said «no free time on this day» for every day and «Окна» was blank, with no word why: the owner's first tap looked
/// like a broken app. Both now say why and lead to the section where times are opened.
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

FakeJoop _afterSignUp(String why) => FakeJoop()
  ..freeSlots.clear()
  ..schedule.clear()
  ..nothingAhead = why;

void main() {
  testWidgets('a new owner taps «Записать»: why there is nothing to book into, and the way to open times', (tester) async {
    final server = _afterSignUp('example');
    await _signIn(tester, server);
    await tester.tap(find.byKey(const Key('new-booking')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.nothingToBook('example', 'Врачи')), findsOneWidget);
    expect(S.current.nothingToBook('example', 'Врачи'), contains('только пример'));
    expect(find.text(S.current.noFreeTimes), findsNothing); // not «no free time on this day», true of every day

    await tester.tap(find.byKey(const Key('open-people')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('people-list')), findsOneWidget); // «Врачи», where people are added and times opened
    // the owner adds a doctor and opens her times there, then comes back: the picker asks again
    server
      ..nothingAhead = ''
      ..freeSlots.add({'id': 41, 'start_local': '2026-11-13T15:00:00', 'staff_id': 4, 'staff': 'Асель', 'seats_left': 1, 'seats': 1});
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('nothing-to-book')), findsNothing);
    expect(find.textContaining('15:00'), findsWidgets);
  });

  testWidgets('each reason has its own words, and a day that is simply full keeps the old ones', (tester) async {
    final server = _afterSignUp('nobody');
    await _signIn(tester, server);
    await tester.tap(find.byKey(const Key('new-booking')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.nothingToBook('nobody', 'Врачи')), findsOneWidget);
    expect(S.current.nothingToBook('nobody', 'Врачи'), contains('пуст'));
    expect(S.current.nothingToBook('no_times', 'Врачи'), allOf(contains('«Врачи»'), isNot(contains('пример'))));
    await tester.pageBack();
    await tester.pumpAndSettle();

    // times exist on another day: this day is just full, and nothing sends the owner to «Врачи»
    server.freeSlots.add({'id': 41, 'start_local': '2026-11-20T15:00:00', 'staff_id': 4, 'staff': 'Асель', 'seats_left': 1, 'seats': 1});
    await tester.tap(find.byKey(const Key('new-booking')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.noFreeTimes), findsOneWidget);
    expect(find.byKey(const Key('nothing-to-book')), findsNothing);
    expect(find.byKey(const Key('open-people')), findsNothing);
  });

  testWidgets('«Окна» says it too', (tester) async {
    final server = _afterSignUp('example');
    await _signIn(tester, server);
    await tester.tap(find.byKey(const Key('app-menu')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('menu-schedule')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.nothingToBook('example', 'Врачи')), findsOneWidget);
    expect(find.text(S.current.noTimes), findsNothing);
    await tester.tap(find.byKey(const Key('open-people')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('people-list')), findsOneWidget);
  });

  testWidgets('a master is told there is no time ahead, without a button to a section that is not hers', (tester) async {
    final server = _afterSignUp('no_times')..role = 'master';
    await _signIn(tester, server);
    await tester.tap(find.byKey(const Key('new-booking')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.nothingToBook('no_times', '')), findsOneWidget);
    expect(S.current.nothingToBook('no_times', ''), isNot(contains('«')));
    expect(find.byKey(const Key('open-people')), findsNothing);
  });

  test('the Kyrgyz words name the section too', () {
    for (final why in ['example', 'nobody', 'no_times']) {
      expect(S.ky.nothingToBook(why, 'Дарыгерлер'), contains('«Дарыгерлер»'));
    }
    expect(S.ky.nothingToBook('example', ''), isNot(contains('«')));
    expect(S.ky.openSection('Дарыгерлер'), contains('«Дарыгерлер»'));
  });
}
