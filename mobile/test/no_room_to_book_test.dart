import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// A hotel straight after sign-up has only the example's rooms, and nobody is booked into an example. «Забронировать»
/// said «На эти даты свободных нет» for any dates, with no word why: the wall «Записать» had, in the other kind of
/// booking. It now says why and leads to «Номера», where the owner writes their own.
Future<void> _signIn(WidgetTester tester, FakeJoop server) async {
  SharedPreferences.setMockInitialValues({});
  tester.view.physicalSize = const Size(1080, 5200);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
      JoopApp(repository: server.repository(), customers: server.customers(), today: DateTime(2026, 11, 16)));
  await tester.pumpAndSettle();
  await tester.enterText(find.byKey(const Key('company')), 'uyut');
  await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
  await tester.tap(find.byKey(const Key('login')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('a new hotel taps «Забронировать»: why there is no room to book, and the way to write its own', (tester) async {
    final server = FakeJoop(hotel: true)..noRooms = 'example';
    await _signIn(tester, server);
    await tester.tap(find.byKey(const Key('new-stay')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.nothingToStay('example', 'Номера')), findsOneWidget);
    expect(S.current.nothingToStay('example', 'Номера'), allOf(contains('только пример'), contains('«Номера»')));
    expect(find.text(S.current.noRoomsFree), findsNothing); // not «none free for these dates», true of any dates
    await tester.tap(find.byKey(const Key('stay-day-more'))); // other dates do not change it
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('nothing-to-book')), findsOneWidget);

    await tester.tap(find.byKey(const Key('open-people')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('people-list')), findsOneWidget); // «Номера», where rooms are written
    server.noRooms = ''; // the owner writes a room there and comes back: the list is asked again
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('nothing-to-book')), findsNothing);
    expect(find.byKey(const Key('stay-room-1')), findsOneWidget);
  });

  testWidgets('an empty section has its own words, and a full hotel keeps the old ones', (tester) async {
    final server = FakeJoop(hotel: true)..noRooms = 'nobody';
    await _signIn(tester, server);
    await tester.tap(find.byKey(const Key('new-stay')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.nothingToStay('nobody', 'Номера')), findsOneWidget);
    expect(S.current.nothingToStay('nobody', 'Номера'), allOf(contains('пуст'), isNot(contains('пример'))));
    expect(find.byKey(const Key('open-people')), findsOneWidget);
    await tester.pageBack();
    await tester.pumpAndSettle();

    // the owner's rooms are all taken for these dates: that is the dates' matter, and nothing sends them to «Номера»
    server
      ..noRooms = ''
      ..roomsTaken = true;
    await tester.tap(find.byKey(const Key('new-stay')));
    await tester.pumpAndSettle();
    expect(find.text(S.current.noRoomsFree), findsOneWidget);
    expect(find.byKey(const Key('nothing-to-book')), findsNothing);
    expect(find.byKey(const Key('open-people')), findsNothing);
  });

  test('the words fit a booking by dates in both languages, with and without the section\'s name', () {
    for (final s in [S.ru, S.ky]) {
      for (final why in ['example', 'nobody']) {
        expect(s.nothingToStay(why, 'Машины'), contains('«Машины»'));
        expect(s.nothingToStay(why, ''), isNot(contains('«')));
      }
    }
    // a room is reserved, not «записана»: none of the words of a booking for a time
    expect(S.ru.nothingToStay('example', 'Номера'), isNot(anyOf(contains('запис'), contains('время'))));
    expect(S.ru.nothingToStay('nobody', 'Залы'), isNot(anyOf(contains('запис'), contains('время'))));
  });
}
