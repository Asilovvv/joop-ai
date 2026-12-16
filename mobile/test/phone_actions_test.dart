import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/phone_links.dart';
import 'package:joop_mobile/ui/phone_actions.dart';

/// A customer's phone is a tap away from a call, a WhatsApp chat or a copy (ui/phone_actions.dart). The phone's
/// dialer and browser are reached through MainActivity.kt's channel; here a fake answers for them.
void main() {
  const channel = MethodChannel('kg.joop/browser');
  final calls = <MethodCall>[];
  var opens = true;
  String? copied;

  setUp(() {
    calls.clear();
    opens = true;
    copied = null;
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return opens;
    });
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String;
      return null;
    });
  });

  test('the number as the dialer and WhatsApp take it', () {
    expect(dialNumber('+996 700 112 233'), '+996700112233');
    expect(dialNumber('0555 123 456'), '+996555123456'); // typed by hand: Kyrgyzstan's +996 without the 0
    expect(dialNumber('+7 701 234 56 78'), '+77012345678');
    expect(dialNumber('12'), '');
    expect(whatsAppUrl('+996700112233'), 'https://wa.me/996700112233');
    expect(whatsAppUrl('0555 123 456', text: 'Ваша запись отменена.'),
        'https://wa.me/996555123456?text=%D0%92%D0%B0%D1%88%D0%B0%20%D0%B7%D0%B0%D0%BF%D0%B8%D1%81%D1%8C%20%D0%BE%D1%82%D0%BC%D0%B5%D0%BD%D0%B5%D0%BD%D0%B0.');
    expect(whatsAppUrl('103'), isNull); // a short number has no WhatsApp
  });

  Future<void> openSheet(WidgetTester tester) async {
    await tester.tap(find.byKey(const Key('phone-chip')));
    await tester.pumpAndSettle();
  }

  testWidgets('a tap on the phone: call, WhatsApp, or the number copied', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: Center(child: PhoneChip('+996700112233')))));
    expect(find.text('+996 700 112 233'), findsOneWidget);
    expect(find.bySemanticsLabel('Позвонить или написать: +996 700 112 233'), findsOneWidget);

    await openSheet(tester);
    expect(find.text('Позвонить'), findsOneWidget);
    expect(find.text('Написать в WhatsApp'), findsOneWidget);
    expect(find.text('Скопировать номер'), findsOneWidget);
    await tester.tap(find.byKey(const Key('phone-call')));
    await tester.pumpAndSettle();
    expect([calls.last.method, calls.last.arguments], ['dial', '+996700112233']); // the dialer, the owner presses call
    expect(find.byKey(const Key('phone-call')), findsNothing); // the sheet closed

    await openSheet(tester);
    await tester.tap(find.byKey(const Key('phone-whatsapp')));
    await tester.pumpAndSettle();
    expect([calls.last.method, calls.last.arguments], ['open', 'https://wa.me/996700112233']);

    await openSheet(tester);
    await tester.tap(find.byKey(const Key('phone-copy')));
    await tester.pumpAndSettle();
    expect(copied, '+996700112233');
    expect(find.text('Номер скопирован'), findsOneWidget);
  });

  testWidgets('a phone that cannot dial (a tablet, no WhatsApp): the number is copied instead', (tester) async {
    opens = false;
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: Center(child: PhoneChip('+996700112233')))));
    await openSheet(tester);
    await tester.tap(find.byKey(const Key('phone-call')));
    await tester.pumpAndSettle();
    expect(calls.single.method, 'dial');
    expect(copied, '+996700112233');
    expect(find.text('Номер скопирован'), findsOneWidget);
  });

  testWidgets('a city number without its code: a call, no WhatsApp', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: Center(child: PhoneChip('541234')))));
    await openSheet(tester);
    expect(find.byKey(const Key('phone-call')), findsOneWidget);
    expect(find.byKey(const Key('phone-whatsapp')), findsNothing);
  });

  testWidgets('a message ready to send rides along to WhatsApp', (tester) async {
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Builder(
          builder: (context) => TextButton(
            onPressed: () => showPhoneActions(context, '+996700112233', text: 'Ваша запись отменена.'),
            child: const Text('go'),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('go'));
    await tester.pumpAndSettle();
    expect(find.text('Ваша запись отменена.'), findsOneWidget); // shown under «Написать в WhatsApp»
    await tester.tap(find.byKey(const Key('phone-whatsapp')));
    await tester.pumpAndSettle();
    expect(calls.last.arguments, startsWith('https://wa.me/996700112233?text='));
  });
}
