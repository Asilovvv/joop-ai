import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// Two weeks before public holidays the Today screen offers to close them; one tap opens «Контакты и часы» with the
/// dates in «Нерабочие дни».
void main() {
  testWidgets('the hint leads to the contacts screen with the dates ready', (tester) async {
    SharedPreferences.setMockInitialValues({});
    tester.view.physicalSize = const Size(1080, 4200);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    final server = FakeJoop()..holiday = {'name': 'Новогодние каникулы и Рождество', 'dates': '31.12–07.01'};
    await tester.pumpWidget(JoopApp(repository: server.repository(), customers: server.customers(), today: DateTime(2026, 12, 20)));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('company')), 'aktish');
    await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
    await tester.tap(find.byKey(const Key('login')));
    await tester.pumpAndSettle();
    expect(find.text('Скоро Новогодние каникулы и Рождество: 31.12–07.01'), findsOneWidget);
    expect(find.text(S.current.holidayLine), findsOneWidget); // a clinic: no times offered on them
    await tester.tap(find.byKey(const Key('holiday-close')));
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(find.byKey(const Key('closed-dates'))).controller!.text, '31.12–07.01');
    await tester.tap(find.byKey(const Key('contacts-save')));
    await tester.pumpAndSettle();
    expect(server.contacts['closed_dates'], '31.12–07.01');
  });

  testWidgets('a hotel reads that its stays are kept off the closed days, a café only what the AI says', (tester) async {
    for (final (server, company, line) in [
      (FakeJoop(hotel: true), 'uyut', S.current.holidayLineStays),
      (FakeJoop(cafe: true), 'navat', S.current.holidayLineOther),
    ]) {
      SharedPreferences.setMockInitialValues({});
      tester.view.physicalSize = const Size(1080, 4200);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      server.holiday = {'name': 'Новогодние каникулы и Рождество', 'dates': '31.12–07.01'};
      await tester.pumpWidget(
          JoopApp(repository: server.repository(), customers: server.customers(), today: DateTime(2026, 12, 20)));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('company')), company);
      await tester.enterText(find.byKey(const Key('password')), 'secret-pass');
      await tester.tap(find.byKey(const Key('login')));
      await tester.pumpAndSettle();
      expect(find.text(line), findsOneWidget, reason: company);
      expect(find.text(S.current.holidayLine), findsNothing, reason: company); // «не предложит запись»: not theirs
      await tester.pumpWidget(const SizedBox()); // the next business signs in from scratch
    }
  });
}
