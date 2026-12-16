import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/data/models.dart';
import 'package:joop_mobile/ui/customer_screen.dart';

/// A hotel guest's card counted the stays in «Визиты» but listed none of them (review of 16 Dec): the server sends
/// `stays` and `stay_kind` with the card, and the card shows them in the history.
Map<String, dynamic> _stay({int id = 1, String status = 'booked', String checkOut = '2026-11-12'}) => {
      'id': id,
      'room': 'Семейный номер',
      'check_in': '2026-11-10',
      'check_out': checkOut,
      'nights': 2,
      'guests': 3,
      'customer_name': 'Нурлан',
      'customer_phone': '+996555101202',
      'customer_key': '555101202',
      'channel': '',
      'conversation_id': null,
      'status': status,
      'manual': true,
      'test': false,
    };

CustomerCard _card(List<Map<String, dynamic>> stays, String kind) => CustomerCard.fromJson({
      'key': '555101202',
      'name': 'Нурлан',
      'phone': '+996555101202',
      'channels': <String>[],
      'visits': 2,
      'spend_som': 0,
      'rating': null,
      'note': '',
      'tags': <String>[],
      'upcoming': null,
      'bookings': <Map<String, dynamic>>[],
      'orders': <Map<String, dynamic>>[],
      'stays': stays,
      'stay_kind': kind,
    });

Future<void> _show(WidgetTester tester, Stay stay, String kind) =>
    tester.pumpWidget(MaterialApp(home: Scaffold(body: StayHistoryTile(stay: stay, kind: kind))));

void main() {
  setUp(() => S.current = S.ru);

  test('the card reads the stays and their kind', () {
    final card = _card([_stay(), _stay(id: 2, status: 'cancelled')], 'room');
    expect(card.stays.length, 2);
    expect(card.stays.last.cancelled, isTrue);
    expect(card.stayKind, 'room');
    expect(_card([], 'room').stays, isEmpty);
  });

  testWidgets('a room shows its guests, a car none, a hall one date', (tester) async {
    final room = _card([_stay()], 'room').stays.first;
    await _show(tester, room, 'room');
    expect(find.text('Семейный номер · ${S.current.stayGuests(3)}'), findsOneWidget);
    await _show(tester, room, 'car');
    expect(find.text('Семейный номер'), findsOneWidget);
    final hall = _card([_stay(checkOut: '2026-11-11')], 'hall').stays.first;
    await _show(tester, hall, 'hall');
    expect(find.textContaining('–'), findsNothing);
  });

  testWidgets('a cancelled stay says so', (tester) async {
    await _show(tester, _card([_stay(status: 'cancelled')], 'room').stays.first, 'room');
    expect(find.text(S.current.stayCancelledTag), findsOneWidget);
  });
}
