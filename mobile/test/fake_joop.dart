import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:joop_mobile/core/api_client.dart';
import 'package:joop_mobile/data/customer_repository.dart';
import 'package:joop_mobile/data/joop_repository.dart';

/// A tiny stand-in for the Joop server's /api/mobile, enough for the app's tests.
class FakeJoop {
  FakeJoop({this.cafe = false, this.hotel = false, this.repair = false}) {
    if (cafe) contacts['orders'] = {'min_order': 500, 'delivery_fee': 150, 'free_delivery_from': 3000, 'example': true};
    if (hotel) {
      people
        ..clear()
        ..addAll([
          {'id': 1, 'name': 'Стандартный номер', 'role': 'номер на двоих', 'handles': '', 'capacity': 2, 'group_size': 6,
            'example': true, 'free': 0},
          {'id': 2, 'name': 'Коттедж', 'role': 'до 6 гостей', 'handles': '', 'capacity': 6, 'group_size': 1,
            'example': true, 'free': 0},
        ]);
    }
  }

  /// A repair shop: receipts in work («В работе»), requests, no cash.
  final bool repair;

  /// The business's clock the account carries (`now_local`); null is a server from before it.
  String? nowLocal;

  /// Bookings whose visit is already over: a cancel tells nobody and asks staff to tell nobody.
  final pastBookings = <int>{};

  /// Receipts (/api/mobile/jobs): the sign-up example's two, one of them ready.
  final jobs = <Map<String, dynamic>>[
    {
      'id': 1, 'number': '1042', 'item': 'Пальто, химчистка', 'status': 'ready', 'customer_name': 'Айпери',
      'customer_phone': '0555 121 212', 'price': '600 сом', 'ready_by': '', 'note': '', 'ready_notified': false,
      'example': true,
    },
    {
      'id': 2, 'number': '1043', 'item': 'iPhone 12, замена экрана', 'status': 'in_progress', 'customer_name': 'Тимур',
      'customer_phone': '0700 343 434', 'price': '4 500 сом', 'ready_by': '2026-11-16', 'note': 'ждём запчасть',
      'ready_notified': false, 'example': true,
    },
  ];

  /// The place card's booking page: '' while customers cannot book there themselves.
  String placeBookUrl = 'https://joop.test/m/aktish/book';

  /// Staff logins (/api/mobile/accounts), and the bodies sent to change them.
  final logins = <Map<String, dynamic>>[];
  final loginCalls = <Map>[];

  Map<String, dynamic> loginsJson() => {
        'company': 'aktish',
        'min_password': 8,
        'masters': true,
        'people': [for (final p in people) if (p['example'] != true) {'id': p['id'], 'name': p['name']}],
        'users': logins,
      };

  /// Phones (last 9 digits) of customers who wrote in a chat: «готов» reaches them.
  final chatPhones = {'555404404'};

  /// Bodies of POST /api/mobile/jobs/{id}.
  final jobChanges = <Map>[];

  static String _last9(Object? phone) {
    final digits = '$phone'.replaceAll(RegExp(r'\D'), '');
    return digits.length < 9 ? '' : digits.substring(digits.length - 9);
  }

  String get _nextNumber => '${50001 + jobs.where((j) => j['example'] != true).length}';

  Map<String, dynamic> jobsJson([String q = '']) {
    final needle = q.trim().toLowerCase();
    final rows = jobs.where((j) => needle.isEmpty || j['number'] == needle ||
        (j['item'] as String).toLowerCase().contains(needle) || (j['customer_name'] as String).toLowerCase().contains(needle));
    const open = {'accepted', 'in_progress', 'ready'};
    return {
      'delivered': false,
      'words': {'item_label': 'Что сдали и что сделать', 'item_placeholder': 'Пальто, химчистка',
        'price_placeholder': '600 сом', 'note_placeholder': 'например: ждём запчасть'},
      'next_number': _nextNumber,
      'open': [for (final j in rows) if (open.contains(j['status'])) j],
      'done': [for (final j in rows) if (!open.contains(j['status'])) j],
    };
  }

  /// A cafe: orders and requests, no bookings.
  final bool cafe;

  /// A guest house: rooms booked by dates («Брони»), requests, no bookings of anyone's time.
  final bool hotel;

  final stays = <Map<String, dynamic>>[
    {
      'id': 7, 'room': 'Семейный номер', 'check_in': '2026-11-16', 'check_out': '2026-11-19', 'nights': 3, 'guests': 2,
      'customer_name': 'Алмаз', 'customer_phone': '+996555667788', 'customer_key': '555667788', 'channel': 'telegram',
      'conversation_id': 70, 'status': 'booked',
    },
    {
      'id': 8, 'room': 'Стандарт', 'check_in': '2026-11-20', 'check_out': '2026-11-21', 'nights': 1, 'guests': 1,
      'customer_name': 'Бакыт', 'customer_phone': '+996700112233', 'customer_key': '700112233', 'channel': 'whatsapp',
      'conversation_id': null, 'status': 'booked', 'test': true,
    },
  ];

  /// A salon whose people live in Altegio: the app does not edit them.
  bool altegio = false;

  /// How long the booking-by-link switch takes to answer.
  Duration setupDelay = Duration.zero;

  /// The launch checklist's state, changed by the two setup calls.
  bool botConnected = false;
  bool pageOn = false;
  bool onlineOn = false;
  final setupCalls = <Map>[];

  /// The summary's hint about public holidays still open for booking ({'name', 'dates'}), null when none.
  Map<String, String>? holiday;

  /// Bookings the server says already fall on the closed dates a save sends.
  int closedBooked = 0;

  /// Contacts and opening hours (/api/mobile/contacts): the hours are still the example's.
  Map<String, dynamic> contacts = {'address': '', 'phone': '+996 555 000 001', 'hours_text': 'Пн–Пт 9:00–18:00',
    'work_start': '09:00', 'work_end': '18:00', 'days_off': [6, 7], 'example': ['hours_text']};

  /// The business's people (/api/mobile/staff): one still the sign-up example.
  final people = <Map<String, dynamic>>[
    {'id': 1, 'name': 'Айгерим', 'role': 'терапевт', 'handles': 'кариес', 'capacity': 0, 'group_size': 0, 'example': false, 'free': 0},
    {'id': 2, 'name': 'Д-р Пример', 'role': 'хирург', 'handles': 'удаление', 'capacity': 0, 'group_size': 0, 'example': true},
  ];
  String? refusePeople;

  Map<String, dynamic> peopleJson() => hotel
      ? {'label': 'Номера', 'item': 'номер', 'capacity': true, 'group': false, 'booking': false, 'units': true,
          'stay_kind': 'room', 'work_start': '08:00', 'work_end': '22:00', 'staff': people}
      : {'label': 'Врачи', 'item': 'врач', 'capacity': false, 'group': false, 'booking': true,
          'work_start': '10:00', 'work_end': '18:00', 'staff': people};

  /// Bodies of POST /api/mobile/staff/{id}/windows.
  final windowsCalls = <Map>[];

  /// The summary's line about the end of the trial or paid month (null: nothing to say).
  Map<String, dynamic>? period;

  /// The summary's `ai`: whether customers get the AI's answers now (ok, off, stopped, down).
  String aiState = 'ok';

  /// The owner's test chat (/api/mobile/try).
  final tryChat = <Map<String, dynamic>>[];

  /// What «Новый диалог» cancelled, as the server words it ('' sends no `what`, as an older server).
  String tryWhat = '';

  /// The price list comes from the salon's Altegio (the setup step and GET /api/mobile/services say so).
  bool pricesAltegio = false;

  /// Contradictions the server found in the owner's settings (joop/conflicts.py).
  List<Map<String, dynamic>> conflicts = [];

  Map<String, dynamic> setupJson([List<Map> notes = const []]) => {
        'steps': [
          {'key': 'prices', 'done': false, 'title': 'Прайс: 3, из них пример: 1', 'hint': 'Услуги и цены.', 'panel': 'https://joop.test/panel/services', 'altegio': pricesAltegio},
          {'key': 'telegram', 'done': botConnected, 'title': 'Telegram-бот', 'hint': 'Клиенты пишут боту.', 'panel': 'https://joop.test/panel/channels'},
          {'key': 'try', 'done': tryChat.isNotEmpty, 'title': 'Проверьте ИИ', 'hint': 'Напишите как клиент.', 'panel': 'https://joop.test/panel/try'},
          {'key': 'contacts', 'done': contacts['example'].isEmpty && contacts['address'] != '', 'title': 'Контакты и часы работы', 'hint': 'Осталось указать: адрес.', 'panel': 'https://joop.test/panel/settings'},
          {'key': hotel ? 'rooms' : 'staff', 'done': people.isNotEmpty && people.every((p) => p['example'] != true), 'title': '${hotel ? 'Номера' : 'Врачи'}: ${people.length}', 'hint': 'Впишите своих.', 'panel': 'https://joop.test/panel/staff'},
          {'key': 'hours', 'done': false, 'title': 'Часы работы', 'hint': 'Когда вы открыты.', 'panel': 'https://joop.test/panel/settings'},
        ],
        'telegram': {'connected': botConnected, 'username': botConnected ? 'aktish_bot' : ''},
        'page_booking': {'available': true, 'on': pageOn, 'works': pageOn, 'why': pageOn ? '' : 'off',
            'url': 'https://joop.test/m/aktish/book', 'qr': ['1110111', '1000001', '1011101']},
        if (notes.isNotEmpty) 'notes': notes,
        'conflicts': conflicts,
        'online': {'label': 'Прайс онлайн', 'on': onlineOn, 'tables': false, 'url': 'https://joop.test/m/aktish',
          'qr': ['1110111', '1000001', '1011101']},
      };

  /// Bodies of POST /api/mobile/signup.
  final signups = <Map>[];

  final orders = <Map<String, dynamic>>[
    {
      'id': 41, 'created_at': '2026-11-13T05:10:00Z', 'status': 'new', 'label': 'Новый', 'mode': 'delivery',
      'address': 'Токтогула 1', 'wanted_time': '13:00', 'total': 1200, 'channel': 'telegram', 'comment': '',
      'customer': {'name': 'Азамат', 'phone': '+996555000111'},
      'lines': [{'name': 'Плов', 'quantity': 2, 'unit_price': 600}],
      'next': [{'status': 'accepted', 'label': 'Принять'}, {'status': 'cancelled', 'label': 'Отменить'}],
    },
  ];
  /// «Разбор недели»: the dialogues the AI answered and lost, as joop/web/mobile.py `_review` sends them. Empty
  /// unless a test fills it: «Сегодня» then shows no card, as for a business with nothing to read.
  final review = <Map<String, dynamic>>[];

  /// What the app sent for each dialogue it read: {'id', 'action', 'question', 'question_ky', 'answer'}.
  final reviewed = <Map<String, dynamic>>[];

  final leads = <Map<String, dynamic>>[
    {
      'id': 9, 'created_at': '2026-11-13T06:00:00Z', 'kind': 'handoff', 'summary': 'Можно банкет на 40 человек?',
      'details': '', 'status': 'new', 'channel': 'whatsapp', 'customer': {'name': 'Айбек', 'phone': ''}, 'closed_by': '',
      'conversation_id': 70,
    },
  ];

  final chats = <Map<String, dynamic>>[
    {'id': 70, 'channel': 'whatsapp', 'customer': {'name': 'Айбек', 'phone': '+996700111222'},
     'last_message_at': '2026-11-13T06:00:05Z', 'last': {'role': 'ai', 'text': 'Передал вопрос администратору.'},
     'ai_paused': false, 'blocked': false},
    {'id': 71, 'channel': 'telegram', 'customer': {'name': 'Динара', 'phone': ''},
     'last_message_at': '2026-11-12T09:00:00Z', 'last': {'role': 'customer', 'text': 'Спасибо!'},
     'ai_paused': true, 'blocked': false},
  ];

  /// Dialogues behind requests; a non-empty reply_blocked makes the reply fail as the server does.
  final dialogues = <int, Map<String, dynamic>>{
    70: {
      'id': 70, 'channel': 'whatsapp', 'customer': {'name': 'Айбек', 'phone': '+996700111222'},
      'ai_paused': false, 'reply_blocked': '',
      'quick_replies': [
        {'id': 1, 'title': 'Перезвоним', 'text': 'Айбек, спасибо! Администратор перезвонит вам в ближайшие 15 минут.'},
      ],
      'messages': [
        {'id': 1, 'role': 'customer', 'text': 'Можно банкет на 40 человек?', 'created_at': '2026-11-13T06:00:00Z', 'author': ''},
        {'id': 2, 'role': 'ai', 'text': 'Передал вопрос администратору.', 'created_at': '2026-11-13T06:00:05Z', 'author': ''},
      ],
    },
  };

  final bookings = <Map<String, dynamic>>[
    _booking(1, '2026-11-13T10:00:00', 'Айгуль', 'whatsapp'),
    _booking(2, '2026-11-13T15:30:00', 'Бакыт', 'telegram'),
    _booking(3, '2026-11-14T09:00:00', 'Нурлан', 'instagram'),
  ];
  final calls = <String>[];

  /// How many next GET /api/mobile/orders fail, as a dropped connection would.
  int ordersFailures = 0;

  /// The day's times by person, for «Окна».
  final schedule = <Map<String, dynamic>>[
    {
      'id': 1, 'name': 'Др. Асанова', 'from_altegio': false,
      'slots': [
        {'id': 41, 'start_local': '2026-11-13T12:00:00', 'state': 'booked', 'seats': 1, 'taken': 1, 'customer': 'Айгуль'},
        {'id': 42, 'start_local': '2026-11-13T13:00:00', 'state': 'free', 'seats': 1, 'taken': 0, 'customer': ''},
        {'id': 43, 'start_local': '2026-11-13T14:00:00', 'state': 'busy', 'seats': 1, 'taken': 0, 'customer': ''},
      ],
    },
    {
      'id': 2, 'name': 'Др. Бекова', 'from_altegio': true,
      'slots': [
        {'id': 51, 'start_local': '2026-11-13T12:00:00', 'state': 'free', 'seats': 1, 'taken': 0, 'customer': ''},
      ],
    },
  ];

  final customerRows = <Map<String, dynamic>>[
    {'key': '700000001', 'name': 'Айгуль', 'phone': '+996700000001', 'channels': ['whatsapp'], 'visits': 3,
     'spend_som': 4500, 'last_visit_local': '2026-11-02T10:00:00', 'tags': ['VIP'], 'note': ''},
    {'key': '555123456', 'name': 'Бакыт', 'phone': '+996555123456', 'channels': [], 'visits': 1,
     'spend_som': 500, 'last_visit_local': null, 'tags': [], 'note': ''},
  ];

  /// owner | staff | master: who the dental login signs in as.
  String role = 'owner';
  Map<String, int> aiFigures = {'conversations': 128, 'off_hours_conversations': 41, 'bookings': 37,
    'off_hours_bookings': 12, 'requests': 5, 'handed_to_people': 9};

  final services = <Map<String, dynamic>>[
    {'id': 1, 'name': 'Консультация', 'price': '500', 'category': 'Терапия', 'available': true},
    {'id': 2, 'name': 'Отбеливание', 'price': 'от 8 000', 'category': '', 'available': false, 'example': true},
    {'id': 3, 'name': 'Зубная щётка', 'price': '300', 'category': '', 'available': false, 'sold_out': true},
  ];

  /// Price-list edits: how long the server takes, and a refusal to answer them with (an Altegio salon).
  Duration editDelay = Duration.zero;
  String? refuseEdits;

  /// Free times staff can book a customer into; booking one takes it, as on the server.
  /// A hotel with nothing to book on any dates and why: `example` (only the sign-up example's rooms) or `nobody`.
  String noRooms = '';

  /// Every room of the hotel is taken for the dates asked.
  bool roomsTaken = false;

  /// Why no day has a time, sent when [freeSlots] or [schedule] holds nothing: `example`, `nobody` or `no_times`.
  String nothingAhead = '';

  final freeSlots = <Map<String, dynamic>>[
    {'id': 31, 'start_local': '2026-11-13T12:00:00', 'staff_id': 1, 'staff': 'Др. Асанова', 'seats_left': 1, 'seats': 1},
    {'id': 32, 'start_local': '2026-11-13T17:00:00', 'staff_id': 2, 'staff': 'Др. Бекова', 'seats_left': 1, 'seats': 1},
  ];

  /// Messages the web chat received, and staff replies waiting for the app to ask.
  final chat = <Map<String, dynamic>>[];
  final staffReplies = <Map<String, dynamic>>[];

  static Map<String, dynamic> _booking(int id, String start, String name, String channel) => {
        'id': id,
        'start_local': start,
        'service': 'Чистка зубов',
        'staff': 'Др. Асанова',
        'customer': {'name': name, 'phone': '+996700000001'},
        'channel': channel,
        'status': 'booked',
        'confirmed': id == 1,
        'suggested_som': 1500,
        'paid': null,
        'customer_key': id == 1 ? '700000001' : '',
      };

  /// Notes saved on customer cards, by key.
  final notes = <String, Map<String, dynamic>>{};

  static const token = 'good-token';

  /// The language each request was sent in (Accept-Language), by path.
  final languages = <String, String>{};

  late final client = MockClient((request) async {
    final path = request.url.path;
    calls.add('${request.method} $path');
    languages[path] = request.headers['Accept-Language'] ?? '';
    http.Response json(Object body, [int status = 200]) =>
        http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json; charset=utf-8'});
    final account = repair
        ? {
            'business': {'id': 4, 'slug': 'remont', 'name': 'Мастер Ремонт', 'niche': 'repair'},
            'who': 'Владелец',
            'role': 'owner',
            // a repair shop takes requests, not bookings: «Сегодня» shows them (joop/web/mobile.py)
            'sections': {'bookings': false, 'today': true, 'orders': false, 'leads': true, 'cash': false, 'stays': false, 'jobs': true},
            'people_label': 'Мастера',
          }
        : hotel
        ? {
            'business': {'id': 3, 'slug': 'uyut', 'name': 'Гостевой дом Уют', 'niche': 'hotel'},
            'who': 'Владелец',
            'role': 'owner',
            'sections': {'bookings': false, 'today': true, 'orders': false, 'leads': true, 'cash': false, 'stays': true},
            'stay_kind': 'room',
            'people_label': 'Номера',
          }
        : cafe
        ? {
            'business': {'id': 2, 'slug': 'navat', 'name': 'Нават', 'niche': 'restaurant'},
            'who': 'Владелец',
            'role': 'owner',
            'sections': {'bookings': false, 'today': true, 'orders': true, 'leads': true},
          }
        : {
            'business': {'id': 1, 'slug': 'aktish', 'name': 'Ак-Тиш Дент', 'niche': 'dental'},
            'who': role == 'master' ? 'Айгерим' : 'Владелец',
            'role': role,
            'sections': {'bookings': true, 'orders': false, 'leads': role != 'master', 'cash': true},
            'people_label': role == 'master' || altegio ? '' : languages[path] == 'ky' ? 'Дарыгерлер' : 'Врачи',
          };
    if (nowLocal != null) account['now_local'] = nowLocal!;
    if (path == '/api/mobile/places/aktish') {
      return json({
        'slug': 'aktish', 'name': 'Ак-Тиш Дент', 'niche': 'dental', 'description': 'Семейная стоматология',
        'address': 'ул. Киевская, 95', 'phone': '+996700000000', 'hours': 'Пн–Сб 9:00–19:00', 'booking': true,
        'book_url': placeBookUrl, 'page_url': 'https://joop.test/m/aktish', 'page_label': 'Прайс онлайн',
        'services': [
          {'id': 1, 'name': 'Консультация', 'name_ky': 'Кеңеш берүү', 'price': '500', 'category': ''},
        ],
      });
    }
    if (path.startsWith('/api/mobile/places/')) return json({'error': 'Такой компании нет или её чат выключен.'}, 404);
    if (path == '/c/aktish/chat') {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      chat.add(body);
      return json({'reply': 'Консультация стоит 500 сом. Свободно завтра в 10:00, записать?', 'visitor': body['visitor']});
    }
    if (path == '/c/aktish/updates') {
      final after = int.parse(request.url.queryParameters['after'] ?? '0');
      return json({'messages': staffReplies.where((m) => (m['id'] as int) > after).toList()});
    }
    if (path == '/api/mobile/niches') {
      return json({'niches': [{'key': 'beauty', 'label': 'Салон красоты'}, {'key': 'dental', 'label': 'Стоматология'},
          {'key': 'other', 'label': 'Другой бизнес'}], 'trial_days': 14});
    }
    if (path == '/api/mobile/signup') {
      final body = jsonDecode(request.body) as Map;
      signups.add(body);
      if ((body['password'] as String).length < 8) {
        return json({'error': 'Укажите название, телефон и пароль не короче 8 символов.'}, 422);
      }
      return json({'token': token, 'setup_path': '/panel/setup', 'who': 'Владелец', 'role': 'owner',
          'business': {'id': 9, 'slug': 'salon-aygerim', 'name': body['name'], 'niche': body['niche']},
          'sections': {'bookings': true, 'orders': false, 'leads': true, 'cash': true}});
    }
    if (path == '/api/mobile/login') {
      final body = jsonDecode(request.body) as Map;
      if (body['company'] == (repair ? 'remont' : hotel ? 'uyut' : cafe ? 'navat' : 'aktish') &&
          body['password'] == 'secret-pass') {
        return json({'token': token, ...account});
      }
      return json({'error': 'Неверный логин или пароль.'}, 401);
    }
    if (request.headers['Authorization'] != 'Bearer $token') return json({'error': 'Войдите заново.'}, 401);
    if (path == '/api/mobile/me') return json(account);
    if (path == '/api/mobile/setup') return json(setupJson());
    if (path == '/api/mobile/accounts' && request.method == 'GET') return json(loginsJson());
    if (path.startsWith('/api/mobile/accounts')) {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      loginCalls.add({'path': path, ...body});
      if (body.containsKey('password') && (body['password'] as String).length < 8) {
        return json({'error': 'Пароль должен быть не короче 8 символов.'}, 422);
      }
      final one = RegExp(r'^/api/mobile/accounts/(\d+)/(active|password)$').firstMatch(path);
      if (one != null) {
        final user = logins.firstWhere((u) => u['id'] == int.parse(one.group(1)!));
        if (one.group(2) == 'active') user['active'] = body['active'];
        return json(loginsJson());
      }
      final login = (body['login'] as String).toLowerCase();
      if (logins.any((u) => u['login'] == login)) return json({'error': 'Такой логин уже есть.'}, 422);
      final master = people.where((p) => p['id'] == body['staff_id']).firstOrNull;
      logins.add({'id': 1 + logins.length, 'name': body['name'], 'login': login, 'active': true,
        'staff_id': master?['id'], 'staff_name': master?['name'] ?? '', 'last_login_local': null});
      return json({...loginsJson(), 'added': login});
    }
    if (path == '/api/mobile/jobs' && request.method == 'GET') return json(jobsJson(request.url.queryParameters['q'] ?? ''));
    if (path == '/api/mobile/jobs/example/delete') {
      final before = jobs.length;
      jobs.removeWhere((j) => j['example'] == true);
      return json({'removed': before - jobs.length, ...jobsJson()});
    }
    final jobMatch = RegExp(r'^/api/mobile/jobs/(\d+)$').firstMatch(path);
    if (jobMatch != null) {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      jobChanges.add(body);
      final job = jobs.firstWhere((j) => j['id'] == int.parse(jobMatch.group(1)!));
      final becameReady = body['status'] == 'ready' && job['status'] != 'ready' && job['ready_notified'] != true;
      job
        ..['status'] = body['status']
        ..['note'] = body['note']
        ..['price'] = body['price'];
      if ((body['ready_by'] as String).isNotEmpty) job['ready_by'] = body['ready_by'];
      bool? told;
      if (becameReady) {
        told = chatPhones.contains(_last9(job['customer_phone']));
        job['ready_notified'] = told;
      }
      return json({...jobsJson(request.url.queryParameters['q'] ?? ''), 'job': job, 'customer_told': told});
    }
    if (path == '/api/mobile/jobs') {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      if ((body['item'] as String).trim().isEmpty || _last9(body['customer_phone']).isEmpty) {
        return json({'error': 'Укажите, что сдали, и телефон клиента — по ним ИИ найдёт заказ.'}, 400);
      }
      final number = (body['number'] as String).isEmpty ? _nextNumber : body['number'] as String;
      if (jobs.any((j) => j['number'] == number)) return json({'error': 'Квитанция №$number уже есть.'}, 409);
      final job = {...body, 'id': 10 + jobs.length, 'number': number, 'status': 'accepted', 'ready_notified': false,
        'example': false};
      jobs.insert(0, job);
      return json({...jobsJson(), 'job': job});
    }
    if (path == '/api/mobile/staff' && request.method == 'GET') return json(peopleJson());
    if (path.startsWith('/api/mobile/staff')) {
      if (refusePeople != null) return json({'error': refusePeople}, 409);
      if (path == '/api/mobile/staff/example/delete') {
        final before = people.length;
        people.removeWhere((x) => x['example'] == true);
        return json({'removed': before - people.length, ...peopleJson()});
      }
      final win = RegExp(r'^/api/mobile/staff/(\d+)/windows$').firstMatch(path);
      if (win != null) {
        final body = jsonDecode(request.body) as Map;
        windowsCalls.add(body);
        final person = people.firstWhere((x) => x['id'] == int.parse(win.group(1)!));
        final created = person['free'] == 0 ? (body['days'] as int) * 8 : 0; // times already open are kept
        person['free'] = (person['free'] as int) + created;
        return json({'created': created, ...peopleJson()});
      }
      final del = RegExp(r'^/api/mobile/staff/(\d+)/delete$').firstMatch(path);
      if (del != null) {
        people.removeWhere((x) => x['id'] == int.parse(del.group(1)!));
        return json(peopleJson());
      }
      final body = {...jsonDecode(request.body) as Map<String, dynamic>, 'example': false};
      final upd = RegExp(r'^/api/mobile/staff/(\d+)$').firstMatch(path);
      if (upd != null) {
        people.firstWhere((x) => x['id'] == int.parse(upd.group(1)!)).addAll(body);
      } else {
        people.add({'id': 10 + people.length, ...body});
      }
      return json(peopleJson());
    }
    if (path == '/api/mobile/contacts' && request.method == 'GET') return json(contacts);
    if (path == '/api/mobile/contacts') {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      if ((body['work_end'] as String).compareTo(body['work_start'] as String) <= 0) {
        return json({'error': 'Конец рабочего дня должен быть позже начала.'}, 422);
      }
      const terms = ['min_order', 'delivery_fee', 'free_delivery_from'];
      contacts = {
        for (final e in body.entries) if (!terms.contains(e.key)) e.key: e.value,
        'example': body['hours_text'] == 'Пн–Пт 9:00–18:00' ? ['hours_text'] : [],
        'orders': contacts['orders'] == null ? null : {for (final t in terms) t: body[t], 'example': false},
      };
      return json({...contacts, 'booked_on_closed': (body['closed_dates'] as String? ?? '').isEmpty ? 0 : closedBooked});
    }
    if (path == '/api/mobile/try' && request.method == 'GET') return json({'messages': tryChat});
    if (path == '/api/mobile/try') {
      final text = (jsonDecode(request.body) as Map)['text'] as String;
      final n = tryChat.length;
      tryChat.addAll([
        {'id': n + 1, 'role': 'customer', 'text': text, 'created_at': '2026-11-13T07:00:00Z', 'author': ''},
        {'id': n + 2, 'role': 'ai', 'text': 'Консультация стоит 500 сом. Записать вас на завтра в 10:00?', 'created_at': '2026-11-13T07:00:02Z', 'author': ''},
      ]);
      return json({'messages': tryChat, 'notes': []});
    }
    if (path == '/api/mobile/try/reset') {
      tryChat.clear();
      return json({'cancelled': 1, if (tryWhat.isNotEmpty) 'what': tryWhat, 'messages': []});
    }
    if (path == '/api/mobile/setup/telegram') {
      final body = jsonDecode(request.body) as Map;
      setupCalls.add(body);
      if (body['token'] != '123456:good-token') return json({'error': 'Telegram не принял токен. Скопируйте его из @BotFather целиком.'}, 422);
      botConnected = true;
      return json(setupJson([{'text': 'Бот @aktish_bot подключён.', 'ok': true}]));
    }
    if (path == '/api/mobile/setup/online') {
      final body = jsonDecode(request.body) as Map;
      setupCalls.add(body);
      onlineOn = body['on'] as bool;
      if (!onlineOn) pageOn = false; // booking by link lives on the page
      return json(setupJson());
    }
    if (path == '/api/mobile/setup/page-booking') {
      await Future<void>.delayed(setupDelay); // a slow connection
      final body = jsonDecode(request.body) as Map;
      setupCalls.add(body);
      pageOn = body['on'] as bool;
      return json(setupJson());
    }
    if (path == '/api/mobile/summary') {
      final active = bookings.where((b) => b['status'] == 'booked').toList();
      int on(String day) => active.where((b) => (b['start_local'] as String).startsWith(day)).length;
      return json({'today': on('2026-11-13'), 'tomorrow': on('2026-11-14'), 'week': active.length,
          'next': active.isEmpty ? null : active.first,
          'deposits': active.where((b) => (b['deposit'] as Map?)?['status'] == 'check').toList(),
          'period': period, 'ai': aiState, 'holiday': holiday});
    }
    final deposit = RegExp(r'^/api/mobile/bookings/(\d+)/deposit$').firstMatch(path);
    if (deposit != null) {
      final b = bookings.firstWhere((x) => x['id'] == int.parse(deposit.group(1)!));
      final d = b['deposit'] as Map?;
      if (d == null || !const {'awaiting', 'check', 'overdue'}.contains(d['status'])) {
        return json({'error': 'Эта запись уже не ждёт предоплаты: её отметили раньше или сняли по сроку.'}, 409);
      }
      d['status'] = 'paid';
      return json({'booking': b, 'told': (b['channel'] as String).isNotEmpty});
    }
    final moveTo = RegExp(r'^/api/mobile/bookings/(\d+)/move$').firstMatch(path);
    if (moveTo != null) {
      final b = bookings.firstWhere((x) => x['id'] == int.parse(moveTo.group(1)!));
      final slotId = (jsonDecode(request.body) as Map)['slot_id'];
      final slot = freeSlots.where((x) => x['id'] == slotId).firstOrNull;
      if (slot == null) return json({'error': 'Это время уже занято. Выберите другое.'}, 409);
      freeSlots.remove(slot);
      b['start_local'] = slot['start_local'];
      b['staff'] = slot['staff'];
      final told = (b['channel'] as String).isNotEmpty;
      // nobody told: the words for staff to send themselves (joop/reschedule.py Moved.message)
      return json({'booking': b, 'told': told,
          'message': told ? '' : 'Здравствуйте! Это «Ак-Тиш Дент». Ваша запись перенесена на ${slot['start_local']}.'});
    }
    final pay = RegExp(r'^/api/mobile/bookings/(\d+)/pay$').firstMatch(path);
    if (pay != null) {
      final b = bookings.firstWhere((x) => x['id'] == int.parse(pay.group(1)!));
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      final amount = body['amount'] as int;
      b['paid'] = amount == 0 ? null : {'som': amount, 'method': body['method']};
      b['suggested_som'] = amount == 0 ? 1500 : 0;
      b['movable'] = amount == 0; // a paid visit has happened: it no longer moves
      return json({'booking': b});
    }
    if (path == '/api/mobile/customers') {
      final q = (request.url.queryParameters['q'] ?? '').toLowerCase();
      final tag = request.url.queryParameters['tag'] ?? '';
      final found = customerRows
          .where((c) => (q.isEmpty || (c['name'] as String).toLowerCase().contains(q) || (c['phone'] as String).contains(q)) &&
              (tag.isEmpty || (c['tags'] as List).contains(tag)))
          .toList();
      return json({'customers': found, 'total': found.length, 'tags': ['VIP']});
    }
    final person = RegExp(r'^/api/mobile/customers/(.+)$').firstMatch(path);
    if (person != null) {
      final key = Uri.decodeComponent(person.group(1)!);
      if (key != '700000001') return json({'error': 'Клиент не найден.'}, 404);
      if (request.method == 'POST') {
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        notes[key] = {
          'note': body['note'],
          'tags': [for (final t in (body['tags'] as String).split(',')) if (t.trim().isNotEmpty) t.trim()],
        };
        return json(notes[key]!);
      }
      final mine = bookings.where((b) => b['customer_key'] == key).toList();
      return json({
        'customer': {
          'key': key, 'name': mine.first['customer']['name'], 'phone': '+996700000001', 'channels': ['telegram'],
          'visits': 3, 'spend_som': 4500, 'rating': 4.7, 'note': notes[key]?['note'] ?? '', 'tags': notes[key]?['tags'] ?? [],
          'upcoming': null, 'bookings': mine,
          'orders': [
            {'id': 77, 'created_at': '2026-10-02T08:00:00Z', 'status': 'done', 'label': 'Выполнен', 'mode': 'pickup',
             'total': 600, 'channel': 'telegram', 'customer': {'name': 'x', 'phone': ''},
             'lines': [{'name': 'Зубная паста', 'quantity': 2, 'unit_price': 300}]},
          ],
        },
      });
    }
    if (path == '/api/mobile/cash') {
      final day = request.url.queryParameters['day']!;
      final rows = bookings.where((b) => (b['start_local'] as String).startsWith(day) && b['status'] == 'booked');
      final paid = rows.where((b) => b['paid'] != null);
      final byMethod = <String, int>{};
      for (final b in paid) {
        final p = b['paid'] as Map;
        byMethod[p['method'] as String] = (byMethod[p['method']] ?? 0) + (p['som'] as int);
      }
      final total = byMethod.values.fold(0, (a, b) => a + b);
      return json({
        'day': day, 'total': total, 'by_method': byMethod, 'visits': rows.length,
        'unpaid': rows.where((b) => b['paid'] == null && (b['start_local'] as String).compareTo('${day}T11:00') < 0).toList(),
        'month': {'total': total, 'paid_visits': paid.length},
      });
    }
    if (path == '/api/mobile/slots') {
      final day = request.url.queryParameters['day']!;
      final found = freeSlots.where((x) => (x['start_local'] as String).startsWith(day)).toList();
      return json({'day': day, 'why': found.isEmpty && freeSlots.isEmpty ? nothingAhead : '', 'slots': found});
    }
    if (path == '/api/mobile/bookings' && request.method == 'POST') {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      final slot = freeSlots.where((x) => x['id'] == body['slot_id']).firstOrNull;
      if (slot == null) return json({'error': 'Это время уже занято. Выберите другое.'}, 409);
      if ((body['phone'] as String).isNotEmpty && (body['phone'] as String).length < 9) {
        return json({'error': 'Телефон не похож на номер. Пример: 0555 123 456.'}, 422);
      }
      freeSlots.remove(slot);
      final made = {
        ..._booking(10 + bookings.length, slot['start_local'] as String, body['name'] as String, ''),
        'staff': slot['staff'], 'service': body['service'], 'source': 'staff',
        'customer': {'name': body['name'], 'phone': body['phone']}, 'confirmed': false,
      };
      bookings.add(made);
      return json({'booking': made});
    }
    if (path == '/api/mobile/bookings') {
      final day = request.url.queryParameters['day']!;
      return json({'bookings': bookings.where((b) => (b['start_local'] as String).startsWith(day)).toList()});
    }
    final cancel = RegExp(r'^/api/mobile/bookings/(\d+)/cancel$').firstMatch(path);
    if (cancel != null) {
      final b = bookings.firstWhere((b) => b['id'] == int.parse(cancel.group(1)!));
      if (b['status'] != 'booked') return json({'error': 'Запись уже отменена.'}, 409);
      b['status'] = 'cancelled';
      // the server tells a customer who booked in a messenger chat of a visit still ahead (joop/reschedule.py:
      // tell_cancelled); of one ahead nobody could write to, staff are asked to tell them
      final ahead = !pastBookings.contains(b['id']);
      final told = ahead && const {'telegram', 'whatsapp', 'instagram'}.contains(b['channel']);
      return json({'booking': b, 'waitlist_offered': 0, 'told': told, 'tell_yourself': ahead && !told,
          'message': ahead && !told ? 'Здравствуйте! Это «Ак-Тиш Дент». Ваша запись отменена.' : ''});
    }
    if (path == '/api/mobile/orders') {
      if (ordersFailures > 0) {
        ordersFailures--;
        return json({'error': 'Сервер недоступен.'}, 503);
      }
      return json({'orders': orders});
    }
    final move = RegExp(r'^/api/mobile/orders/(\d+)/status$').firstMatch(path);
    if (move != null) {
      final o = orders.firstWhere((o) => o['id'] == int.parse(move.group(1)!));
      final to = (jsonDecode(request.body) as Map)['status'] as String;
      if (!(o['next'] as List).any((n) => n['status'] == to)) return json({'error': 'Заказ уже «${o['label']}».'}, 409);
      const steps = {
        'accepted': ('Принят', [
          {'status': 'sent', 'label': 'В пути'},
          {'status': 'done', 'label': 'Выполнен'},
          {'status': 'cancelled', 'label': 'Отменить'},
        ]),
        'sent': ('В пути', [
          {'status': 'done', 'label': 'Выполнен'},
          {'status': 'cancelled', 'label': 'Отменить'},
        ]),
        'done': ('Выполнен', <Map<String, String>>[]),
        'cancelled': ('Отменён', <Map<String, String>>[]),
      };
      o['status'] = to;
      o['label'] = steps[to]!.$1;
      o['next'] = steps[to]!.$2;
      return json({'order': o, 'customer_told': to == 'accepted' || to == 'sent' ? true : null, 'why': ''});
    }
    if (path == '/api/mobile/leads') return json({'leads': leads});
    if (path == '/api/mobile/stays/rooms' && noRooms.isNotEmpty) return json({'why': noRooms, 'rooms': []});
    if (path == '/api/mobile/stays/rooms') {
      // the family room is taken on the 18th: free only for dates that leave it out
      final checkIn = request.url.queryParameters['check_in']!, checkOut = request.url.queryParameters['check_out']!;
      final familyFree = roomsTaken || !(checkOut.compareTo('2026-11-18') <= 0 || checkIn.compareTo('2026-11-18') > 0) ? 0 : 1;
      return json({
        'why': '',
        'rooms': [
          {'id': 1, 'name': 'Стандарт', 'capacity': 2, 'free': roomsTaken ? 0 : 2},
          {'id': 2, 'name': 'Семейный номер', 'capacity': 4, 'free': familyFree},
        ]
      });
    }
    if (path == '/api/mobile/stays' && request.method == 'POST') {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      final x = {
        'id': 9, 'room': body['room_id'] == 2 ? 'Семейный номер' : 'Стандарт', 'check_in': body['check_in'],
        'check_out': body['check_out'], 'nights': 2, 'guests': body['guests'], 'customer_name': body['name'],
        'customer_phone': body['phone'], 'customer_key': '', 'channel': '', 'conversation_id': null, 'status': 'booked',
        'manual': true,
      };
      stays.add(x);
      return json({'stay': x});
    }
    if (path == '/api/mobile/stays') return json({'kind': 'room', 'stays': stays});
    final cancelStay = RegExp(r'^/api/mobile/stays/(\d+)/cancel$').firstMatch(path);
    if (cancelStay != null) {
      final x = stays.firstWhere((x) => x['id'] == int.parse(cancelStay.group(1)!));
      final wasBooked = x['status'] == 'booked';
      x['status'] = 'cancelled';
      // the server tells a guest who booked in a messenger chat (joop/stays.py: tell_cancelled); a second cancel
      // changes nothing and asks nobody to tell anyone
      final told = wasBooked && x['conversation_id'] != null;
      return json({'stay': x, 'told': told, 'tell_yourself': wasBooked && !told,
          'message': wasBooked && !told ? 'Здравствуйте! Это «Уют». Ваша бронь отменена.' : ''});
    }
    final done = RegExp(r'^/api/mobile/leads/(\d+)/done$').firstMatch(path);
    if (done != null) {
      final x = leads.firstWhere((x) => x['id'] == int.parse(done.group(1)!));
      x['status'] = 'done';
      x['closed_by'] = 'Владелец';
      return json({'lead': x});
    }
    if (path == '/api/mobile/schedule') {
      final day = request.url.queryParameters['day']!;
      final any = schedule.any((p) => (p['slots'] as List).isNotEmpty);
      return json({
        'day': day,
        'why': any ? '' : nothingAhead,
        'staff': [
          for (final p in schedule)
            {...p, 'slots': (p['slots'] as List).where((x) => (x['start_local'] as String).startsWith(day)).toList()},
        ],
      });
    }
    String reopened(Map x) => (x['customer'] as String).isNotEmpty ? 'booked' : 'free';
    final oneTime = RegExp(r'^/api/mobile/schedule/slots/(\d+)$').firstMatch(path);
    if (oneTime != null) {
      final open = (jsonDecode(request.body) as Map)['open'] as bool;
      final x = schedule.expand((p) => p['slots'] as List).firstWhere((x) => x['id'] == int.parse(oneTime.group(1)!)) as Map;
      x['state'] = open ? reopened(x) : 'closed';
      return json({'changed': 1, 'offered': 0, 'bookings': []});
    }
    if (path == '/api/mobile/schedule/day') {
      final body = jsonDecode(request.body) as Map;
      final person = schedule.firstWhere((p) => p['id'] == body['staff_id']);
      if (person['from_altegio'] == true) return json({'error': 'Расписание из Altegio.'}, 409);
      final open = body['open'] as bool;
      final mine = (person['slots'] as List).cast<Map>().where((x) => (x['start_local'] as String).startsWith(body['day'] as String));
      var changed = 0;
      for (final x in mine) {
        if (open ? x['state'] == 'closed' : x['state'] != 'closed') changed++;
        x['state'] = open ? (x['state'] == 'closed' ? reopened(x) : x['state']) : 'closed';
      }
      return json({
        'changed': changed, 'offered': open ? 2 : 0,
        'bookings': open ? [] : [bookings.first],
      });
    }
    if (path == '/api/mobile/review') {
      if (role == 'master') return json({'error': 'Этот раздел мастеру не открыт.'}, 403);
      return json({'items': review});
    }
    if (path.startsWith('/api/mobile/review/')) {
      if (role == 'master') return json({'error': 'Этот раздел мастеру не открыт.'}, 403);
      final id = int.parse(path.split('/').last);
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      final teach = body['action'] == 'teach';
      if (teach && ('${body['question'] ?? ''}'.trim().isEmpty || '${body['answer'] ?? ''}'.trim().isEmpty)) {
        return json({'error': 'Напишите вопрос и ответ — или нажмите «Всё верно».'}, 422);
      }
      if (!review.any((r) => r['id'] == id)) return json({'error': 'Диалог не найден.'}, 404);
      review.removeWhere((r) => r['id'] == id);
      reviewed.add({'id': id, ...body});
      return json({'items': review, 'saved': teach});
    }
    if (path == '/api/mobile/ai-results') {
      if (role == 'master') return json({'error': 'Нет доступа.'}, 403);
      return json({'days': 14, 'figures': repair // a repair shop books no visits: its requests are callbacks (joop/web/mobile.py)
          ? {'conversations': 20, 'off_hours_conversations': 6, 'callbacks': 4, 'handed_to_people': 2}
          : aiFigures});
    }
    if (path == '/api/mobile/conversations') {
      final q = (request.url.queryParameters['q'] ?? '').toLowerCase();
      return json({'conversations': chats.where((c) => q.isEmpty || (c['customer']['name'] as String).toLowerCase().contains(q)).toList()});
    }
    final ai = RegExp(r'^/api/mobile/conversations/(\d+)/ai$').firstMatch(path);
    if (ai != null) {
      final d = dialogues[int.parse(ai.group(1)!)]!;
      final on = (jsonDecode(request.body) as Map)['on'] as bool;
      d['ai_paused'] = !on;
      d['ai_paused_until'] = on ? null : DateTime.now().toUtc().add(const Duration(hours: 24)).toIso8601String();
      return json(d);
    }
    final talk = RegExp(r'^/api/mobile/conversations/(\d+)(/reply)?$').firstMatch(path);
    if (talk != null) {
      final d = dialogues[int.parse(talk.group(1)!)];
      if (d == null) return json({'error': 'Диалог не найден.'}, 404);
      if (talk.group(2) == null) return json(d);
      if ((d['reply_blocked'] as String).isNotEmpty) return json({'error': d['reply_blocked']}, 422);
      final text = (jsonDecode(request.body) as Map)['text'] as String;
      (d['messages'] as List).add(
          {'id': 100, 'role': 'staff', 'text': text, 'created_at': '2026-11-13T07:00:00Z', 'author': 'Владелец'});
      d['ai_paused'] = true;
      final minutes = (d['takeover_minutes'] as int?) ?? 720;
      d['ai_paused_until'] = DateTime.now().toUtc().add(Duration(minutes: minutes)).toIso8601String();
      for (final x in leads.where((x) => x['conversation_id'] == d['id'])) {
        x['status'] = 'done';
        x['closed_by'] = 'Владелец';
      }
      return json(d);
    }
    if (path == '/api/mobile/services' && request.method == 'GET') return json({'services': services, 'altegio': pricesAltegio});
    if (path.startsWith('/api/mobile/services') && request.method == 'POST' && !path.endsWith('/available')) {
      await Future<void>.delayed(editDelay); // a free server waking up
      if (refuseEdits != null) return json({'error': refuseEdits}, 409);
    }
    Map<String, dynamic> edited(Map body) =>
        {'name': body['name'], 'price': body['price'], 'name_ky': body['name_ky'], 'note': body['note'], 'example': false};
    if (path == '/api/mobile/services') {
      final body = jsonDecode(request.body) as Map;
      if ((body['name'] as String).trim().isEmpty) return json({'error': 'Напишите название.'}, 422);
      services.add({'id': 100 + services.length, 'category': '', 'available': true, ...edited(body)});
      return json({'services': services});
    }
    if (path == '/api/mobile/services/example/delete') {
      final before = services.length;
      services.removeWhere((x) => x['example'] == true);
      return json({'removed': before - services.length, 'services': services});
    }
    final del = RegExp(r'^/api/mobile/services/(\d+)/delete$').firstMatch(path);
    if (del != null) {
      services.removeWhere((x) => x['id'] == int.parse(del.group(1)!));
      return json({'services': services});
    }
    final upd = RegExp(r'^/api/mobile/services/(\d+)$').firstMatch(path);
    if (upd != null) {
      services.firstWhere((x) => x['id'] == int.parse(upd.group(1)!)).addAll(edited(jsonDecode(request.body) as Map));
      return json({'services': services});
    }
    final stop = RegExp(r'^/api/mobile/services/(\d+)/available$').firstMatch(path);
    if (stop != null) {
      final x = services.firstWhere((x) => x['id'] == int.parse(stop.group(1)!));
      if (x['sold_out'] == true) return json({'error': 'Закончилось на складе.'}, 409);
      x['available'] = (jsonDecode(request.body) as Map)['available'];
      return json({'service': x});
    }
    return json({'error': 'not found'}, 404);
  });

  ApiClient api() => ApiClient(httpClient: client, baseUrl: 'https://joop.test');

  JoopRepository repository() => JoopRepository(api());

  CustomerRepository customers() => CustomerRepository(api());
}
