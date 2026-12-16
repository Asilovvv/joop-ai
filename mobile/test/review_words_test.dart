import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/data/models.dart';

/// The app's half of four findings of the review of 16 Dec: a shop's customer read «визитов: 0», a café's card said
/// «Записаться самому», an Altegio salon's price step offered the app's editor, and «Новый диалог» called an order and
/// a request «тестовые записи». The server sends what to say (`counts`, `books_places`, `altegio`, `what`).
Map<String, dynamic> _row(Map<String, dynamic> extra) => {
      'key': '555101202',
      'name': 'Нурлан',
      'phone': '+996555101202',
      'channels': ['telegram'],
      'visits': 0,
      'spend_som': 600,
      'last_visit_local': null,
      'tags': <String>[],
      ...extra,
    };

void main() {
  setUp(() => S.current = S.ru);

  test('a shop\'s customer counts orders, a repair shop\'s nothing, an older server visits', () {
    final shop = CustomerRow.fromJson(_row({
      'counts': 'orders',
      'order_count': 2,
      'last_order': '2026-11-01T17:14:00Z',
      'last_order_local': '2026-11-01T23:14:00',
    }));
    expect((shop.counts, shop.orderCount), ('orders', 2));
    expect(shop.lastDay, DateTime(2026, 11, 1, 23, 14)); // the business's day, not the phone's
    expect(S.ru.customerOrdersLine(shop.orderCount, '600 сом'), 'заказов: 2 · 600 сом');
    expect(S.ky.customerOrdersLine(2, '600 сом'), 'буйрутма: 2 · 600 сом');

    final repair = CustomerRow.fromJson(_row({'counts': '', 'last_visit_local': '2026-11-01T10:00:00'}));
    expect(repair.lastDay, isNull);

    final older = CustomerRow.fromJson(_row({'visits': 3, 'last_visit_local': '2026-11-01T10:00:00'}));
    expect((older.counts, older.lastDay), ('visits', DateTime(2026, 11, 1, 10)));
  });

  test('a water delivery\'s card has its order count and keeps it with a new note', () {
    final card = CustomerCard.fromJson({
      ..._row({'counts': 'orders', 'order_count': 12}),
      'rating': null,
      'note': '',
      'upcoming': null,
      'bookings': <Map<String, dynamic>>[],
      'orders': <Map<String, dynamic>>[],
    });
    expect((card.counts, card.orderCount), ('orders', 12));
    final noted = card.withNote('VIP', ['постоянный']);
    expect((noted.counts, noted.orderCount, noted.note), ('orders', 12, 'VIP'));
    expect(S.ru.ordersLabel, 'Заказов');
  });

  test('a café\'s card reserves, an Altegio price step and what «Новый диалог» cancelled', () {
    final cafe = Place.fromJson({'slug': 'cafe', 'name': 'Кафе', 'booking': true, 'books_places': true});
    expect(cafe.booksPlaces, isTrue);
    expect(Place.fromJson({'slug': 'salon', 'name': 'Салон', 'booking': true}).booksPlaces, isFalse);
    expect(S.ru.reserveYourself, 'Забронировать самому — 24/7');

    final step = SetupStep.fromJson(
        {'key': 'prices', 'done': false, 'title': 'Прайс: 0', 'hint': 'Прайс приходит из Altegio', 'altegio': true});
    expect(step.altegio, isTrue);
    expect(SetupStep.fromJson({'key': 'prices', 'done': false, 'title': 'Прайс: 3', 'hint': ''}).altegio, isFalse);
    expect(S.ru.altegioNotLoaded, contains('ещё не загружен'));

    expect(S.ru.testCancelled('1 заказ и 1 заявка'), 'Из теста отменено: 1 заказ и 1 заявка.');
    expect(S.ky.testCancelled('1 буйрутма жана 1 өтүнмө'), 'Тесттен жокко чыгарылды: 1 буйрутма жана 1 өтүнмө.');
  });
}
