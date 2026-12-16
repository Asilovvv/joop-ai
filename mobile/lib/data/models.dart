import 'package:equatable/equatable.dart';

import '../core/clock.dart';
import '../core/strings.dart';

/// The signed-in person and their business, as /api/mobile/login and /api/mobile/me return them.
class Account extends Equatable {
  const Account({
    required this.businessName,
    required this.slug,
    required this.niche,
    required this.who,
    required this.role,
    this.bookings = true,
    bool? today,
    this.orders = false,
    this.leads = true,
    this.cash = false,
    this.stays = false,
    this.jobs = false,
    this.stayKind = 'room',
    this.peopleLabel = '',
  }) : today = today ?? bookings;

  /// Also sets [BusinessClock] from the account's `now_local`: every screen after it writes the business's hours.
  factory Account.fromJson(Map<String, dynamic> json) {
    final business = json['business'] as Map<String, dynamic>;
    final now = json['now_local'];
    if (now is String) BusinessClock.learn(DateTime.parse(now));
    final sections = (json['sections'] as Map?) ?? const {};
    final bookings = (sections['bookings'] as bool?) ?? true;
    return Account(
      bookings: bookings,
      today: (sections['today'] as bool?) ?? bookings, // a server before «today» had it wherever bookings were
      orders: (sections['orders'] as bool?) ?? false,
      leads: (sections['leads'] as bool?) ?? true,
      cash: (sections['cash'] as bool?) ?? false,
      stays: (sections['stays'] as bool?) ?? false,
      jobs: (sections['jobs'] as bool?) ?? false,
      stayKind: (json['stay_kind'] as String?) ?? 'room',
      peopleLabel: (json['people_label'] as String?) ?? '',
      businessName: business['name'] as String,
      slug: business['slug'] as String,
      niche: (business['niche'] as String?) ?? '',
      who: json['who'] as String,
      role: json['role'] as String,
    );
  }

  final String businessName;
  final String slug;
  final String niche;
  final String who;

  /// owner | staff | master (a master sees only her own bookings).
  final String role;

  /// Sections this login opens, by the business's niche: a cafe has orders, a master only her bookings.
  /// [bookings]: visits booked for a time (a clinic, a salon).
  final bool bookings;

  /// «Сегодня»: the day's bookings, or, where customers only leave requests (an event agency, a repair shop),
  /// the new requests; with what the AI did either way.
  final bool today;
  final bool orders;
  final bool leads;

  /// Payments after visits (the panel's Касса).
  final bool cash;

  /// Hotel rooms, cars or banquet halls booked by dates (the panel's «Брони»), and which of the three.
  final bool stays;

  /// room | car | hall
  final String stayKind;

  /// Items left for work and their receipts (the panel's «Заказы в работе»): a repair shop, an optician.
  final bool jobs;

  /// The people screen's title («Специалисты», «Столы»); empty where this login does not edit them.
  final String peopleLabel;

  bool get isOwner => role == 'owner';

  @override
  List<Object?> get props =>
      [businessName, slug, niche, who, role, bookings, today, orders, leads, cash, stays, jobs, stayKind, peopleLabel];
}

/// What a staff cancel or move did for the customer: told in their chat, or left to staff with the words ready to send
/// from their own phone (`message`, the business's name first). A server from before `tell_yourself`: left to staff
/// whenever nobody was told.
class Telling extends Equatable {
  const Telling({this.told = false, this.tellYourself = false, this.message = ''});

  factory Telling.fromJson(Map<String, dynamic> json) {
    final told = (json['told'] as bool?) ?? false;
    return Telling(
      told: told,
      tellYourself: (json['tell_yourself'] as bool?) ?? !told,
      message: (json['message'] as String?) ?? '',
    );
  }

  final bool told;
  final bool tellYourself;
  final String message;

  @override
  List<Object?> get props => [told, tellYourself, message];
}

/// A customer staff should tell themselves, with the words ready to send (ui/phone_actions.dart).
class TellCustomer extends Equatable {
  const TellCustomer({required this.phone, required this.text});

  final String phone;
  final String text;

  /// Only when staff are to tell someone they can reach.
  static TellCustomer? from(Telling telling, String phone) =>
      telling.tellYourself && phone.isNotEmpty ? TellCustomer(phone: phone, text: telling.message) : null;

  @override
  List<Object?> get props => [phone, text];
}

class Booking extends Equatable {
  const Booking({
    required this.id,
    required this.start,
    required this.service,
    required this.staff,
    required this.customerName,
    required this.customerPhone,
    required this.channel,
    required this.status,
    required this.confirmed,
    this.paidSom = 0,
    this.paidMethod = '',
    this.suggestedSom = 0,
    this.customerKey = '',
    this.movable = true,
    this.depositDue = 0,
    this.depositStatus = '',
    this.depositDeadline,
    this.source = '',
  });

  factory Booking.fromJson(Map<String, dynamic> json) {
    final customer = (json['customer'] as Map?) ?? const {};
    return Booking(
      id: json['id'] as int,
      // The business's local time, as the server stores it.
      start: DateTime.parse(json['start_local'] as String),
      service: (json['service'] as String?) ?? '',
      staff: (json['staff'] as String?) ?? '',
      customerName: (customer['name'] as String?) ?? '',
      customerPhone: (customer['phone'] as String?) ?? '',
      channel: (json['channel'] as String?) ?? '',
      status: json['status'] as String,
      confirmed: (json['confirmed'] as bool?) ?? false,
      paidSom: ((json['paid'] as Map?)?['som'] as int?) ?? 0,
      paidMethod: ((json['paid'] as Map?)?['method'] as String?) ?? '',
      suggestedSom: (json['suggested_som'] as int?) ?? 0,
      customerKey: (json['customer_key'] as String?) ?? '',
      movable: (json['movable'] as bool?) ?? true,
      depositDue: ((json['deposit'] as Map?)?['due'] as int?) ?? 0,
      depositStatus: ((json['deposit'] as Map?)?['status'] as String?) ?? '',
      depositDeadline: json['deposit'] == null ? null : localTime(json['deposit'] as Map, 'deadline'),
      source: (json['source'] as String?) ?? '',
    );
  }

  final int id;
  final DateTime start;
  final String service;
  final String staff;
  final String customerName;
  final String customerPhone;
  final String channel;

  /// booked | cancelled
  final String status;

  /// The customer answered "да" to the reminder.
  final bool confirmed;

  /// What the customer paid after the visit, som; 0 = not recorded.
  final int paidSom;

  /// cash | card | transfer
  final String paidMethod;

  /// The price-list amount to pre-fill an unpaid visit's payment with; 0 when unknown.
  final int suggestedSom;

  /// The customer's card (the phone's last nine digits, else the chat); empty when there is none.
  final String customerKey;

  /// The visit has not happened (not paid, not hours ago, not kept in Altegio): it can move to another free time.
  final bool movable;

  /// The prepayment the AI asked for, som; 0 when none.
  final int depositDue;

  /// "" | awaiting | check (the customer sent a receipt) | paid | overdue | expired
  final String depositStatus;

  /// Until when the prepayment is expected (local time).
  final DateTime? depositDeadline;

  /// Who made it: ai | staff | api (a partner's system or another assistant, joop/api.py and joop/mcp.py).
  final String source;

  /// Staff can mark the prepayment received (the panel's «Предоплата получена»).
  bool get depositOpen => isActive && const {'awaiting', 'check', 'overdue'}.contains(depositStatus);

  bool get isActive => status == 'booked';
  bool get isPaid => paidSom > 0;

  Booking copyWith({String? status}) => Booking(
        id: id,
        start: start,
        service: service,
        staff: staff,
        customerName: customerName,
        customerPhone: customerPhone,
        channel: channel,
        status: status ?? this.status,
        confirmed: confirmed,
        paidSom: paidSom,
        paidMethod: paidMethod,
        suggestedSom: suggestedSom,
        customerKey: customerKey,
        movable: movable && (status ?? this.status) == 'booked',
        depositDue: depositDue,
        depositStatus: depositStatus,
        depositDeadline: depositDeadline,
        source: source,
      );

  @override
  List<Object?> get props => [
        id, start, service, staff, customerName, customerPhone, channel, status, confirmed, paidSom, paidMethod, //
        suggestedSom, customerKey, movable, depositDue, depositStatus, depositDeadline, source,
      ];
}

class Summary extends Equatable {
  const Summary(
      {required this.today,
      required this.tomorrow,
      required this.week,
      this.next,
      this.deposits = const [],
      this.period,
      this.ai = 'ok',
      this.holiday});

  factory Summary.fromJson(Map<String, dynamic> json) => Summary(
        today: json['today'] as int,
        tomorrow: json['tomorrow'] as int,
        week: json['week'] as int,
        next: json['next'] == null ? null : Booking.fromJson(json['next'] as Map<String, dynamic>),
        deposits: [
          for (final b in (json['deposits'] as List? ?? const [])) Booking.fromJson(b as Map<String, dynamic>)
        ],
        period: json['period'] == null ? null : PeriodLine.fromJson(json['period'] as Map<String, dynamic>),
        ai: (json['ai'] as String?) ?? 'ok',
        holiday: json['holiday'] == null ? null : HolidayHint.fromJson(json['holiday'] as Map<String, dynamic>),
      );

  final int today;
  final int tomorrow;
  final int week;
  final Booking? next;

  /// Upcoming bookings whose prepayment needs a person's look: a receipt was sent, or the deadline passed.
  final List<Booking> deposits;

  /// The panel's line while the AI is about to stop or has stopped for payment; null otherwise.
  final PeriodLine? period;

  /// Whether customers get the AI's answers right now, as the panel's first chip says it: ok; off (the owner's switch);
  /// stopped (payment: [period] says it); down (the model fails for everyone). An older server sends nothing: ok.
  final String ai;

  /// Public holidays within two weeks the owner has not closed yet; null when there are none or they are closed.
  final HolidayHint? holiday;

  @override
  List<Object?> get props => [today, tomorrow, week, next, deposits, period, ai, holiday];
}

class HolidayHint extends Equatable {
  const HolidayHint({required this.name, required this.dates});

  factory HolidayHint.fromJson(Map<String, dynamic> json) =>
      HolidayHint(name: json['name'] as String, dates: json['dates'] as String);

  final String name;

  /// As «Нерабочие дни» takes them: «31.12–07.01».
  final String dates;

  @override
  List<Object?> get props => [name, dates];
}

/// The end of the trial or the paid month (joop/period_end.py), as the panel shows it on every page.
class PeriodLine extends Equatable {
  const PeriodLine({required this.level, required this.text, this.payUrl, this.askOwner = false});

  factory PeriodLine.fromJson(Map<String, dynamic> json) => PeriodLine(
        level: (json['level'] as String?) ?? 'warn',
        text: (json['text'] as String?) ?? '',
        payUrl: json['pay_url'] as String?,
        askOwner: (json['ask_owner'] as bool?) ?? false,
      );

  /// warn: about to stop; error: the AI does not answer customers now.
  final String level;
  final String text;

  /// The billing page, for the owner only, and only when paying is the way out (not while a transfer waits).
  final String? payUrl;

  /// Staff: paying is the owner's, so the line asks them to tell the owner.
  final bool askOwner;

  bool get stopped => level == 'error';

  @override
  List<Object?> get props => [level, text, payUrl, askOwner];
}

class Service extends Equatable {
  const Service({
    required this.id,
    required this.name,
    required this.price,
    required this.category,
    required this.available,
    this.soldOut = false,
    this.fromAltegio = false,
    this.example = false,
    this.nameKy = '',
    this.note = '',
  });

  factory Service.fromJson(Map<String, dynamic> json) => Service(
        id: json['id'] as int,
        name: json['name'] as String,
        price: (json['price'] as String?) ?? '',
        category: (json['category'] as String?) ?? '',
        available: (json['available'] as bool?) ?? true,
        soldOut: (json['sold_out'] as bool?) ?? false,
        fromAltegio: (json['from_altegio'] as bool?) ?? false,
        example: (json['example'] as bool?) ?? false,
        nameKy: (json['name_ky'] as String?) ?? '',
        note: (json['note'] as String?) ?? '',
      );

  final int id;
  final String name;
  final String price;
  final String category;

  /// The AI offers it.
  final bool available;

  /// The stock reached zero: back on sale when the panel's «Склад» gets a new count.
  final bool soldOut;

  /// The salon's Altegio price list sets it, so it is switched there.
  final bool fromAltegio;

  /// Still the sign-up example: the AI does not name it to real customers until the owner changes it.
  final bool example;

  /// The Kyrgyz name, if the owner gave one; the AI uses it in Kyrgyz answers.
  final String nameKy;

  /// What the AI may add about it (duration, what is included).
  final String note;

  /// The owner can put it on the stop list or back from the app.
  bool get switchable => !fromAltegio && !soldOut;

  @override
  List<Object?> get props => [id, name, price, category, available, soldOut, fromAltegio, example, nameKy, note];
}

/// A business's public card, for customers.
class Place extends Equatable {
  const Place({
    required this.slug,
    required this.name,
    required this.niche,
    required this.description,
    required this.address,
    required this.phone,
    required this.hours,
    required this.booking,
    required this.services,
    this.bookUrl = '',
    this.pageUrl = '',
    this.pageLabel = '',
    this.booksPlaces = false,
  });

  factory Place.fromJson(Map<String, dynamic> json) => Place(
        slug: json['slug'] as String,
        name: json['name'] as String,
        niche: (json['niche'] as String?) ?? '',
        description: (json['description'] as String?) ?? '',
        address: (json['address'] as String?) ?? '',
        phone: (json['phone'] as String?) ?? '',
        hours: (json['hours'] as String?) ?? '',
        booking: (json['booking'] as bool?) ?? false,
        bookUrl: (json['book_url'] as String?) ?? '',
        pageUrl: (json['page_url'] as String?) ?? '',
        pageLabel: (json['page_label'] as String?) ?? '',
        booksPlaces: (json['books_places'] as bool?) ?? false,
        services: [
          for (final row in (json['services'] as List? ?? const []))
            Service.fromJson({...(row as Map<String, dynamic>), 'available': true}),
        ],
      );

  final String slug;
  final String name;
  final String niche;
  final String description;
  final String address;
  final String phone;
  final String hours;

  /// The business takes bookings (a clinic, a salon), not only orders or questions.
  final bool booking;
  final List<Service> services;

  /// The booking page while customers can book there themselves, else ''.
  final String bookUrl;

  /// The public page (QR menu, catalogue, prices) while it is open, else '', and its name («Прайс онлайн»).
  final String pageUrl;
  final String pageLabel;

  /// A table or a room is reserved here (a café, a karaoke): the button says so, as the counter card does.
  final bool booksPlaces;

  @override
  List<Object?> get props =>
      [slug, name, niche, description, address, phone, hours, booking, services, bookUrl, pageUrl, pageLabel, booksPlaces];
}

/// A business the customer opened before, kept on the device.
class SavedPlace extends Equatable {
  const SavedPlace(this.slug, this.name);

  factory SavedPlace.fromJson(Map<String, dynamic> json) => SavedPlace(json['slug'] as String, json['name'] as String);

  final String slug;
  final String name;

  Map<String, dynamic> toJson() => {'slug': slug, 'name': name};

  @override
  List<Object?> get props => [slug, name];
}

class ChatMessage extends Equatable {
  const ChatMessage({required this.fromCustomer, required this.text, this.staffId});

  factory ChatMessage.fromJson(Map<String, dynamic> json) =>
      ChatMessage(fromCustomer: json['me'] as bool, text: json['text'] as String, staffId: json['staff'] as int?);

  final bool fromCustomer;
  final String text;

  /// Set for a reply a staff member wrote from the panel (its message id on the server).
  final int? staffId;

  Map<String, dynamic> toJson() => {'me': fromCustomer, 'text': text, if (staffId != null) 'staff': staffId};

  @override
  List<Object?> get props => [fromCustomer, text, staffId];
}

class OrderLine extends Equatable {
  const OrderLine(this.name, this.quantity, this.unitPrice);

  final String name;
  final int quantity;
  final int? unitPrice;

  @override
  List<Object?> get props => [name, quantity, unitPrice];
}

/// A next status the order can take, with the panel's label («Принят», «В пути», «Готов к выдаче»).
class OrderStep extends Equatable {
  const OrderStep(this.status, this.label);

  final String status;
  final String label;

  @override
  List<Object?> get props => [status, label];
}

class Order extends Equatable {
  const Order({
    required this.id,
    required this.createdAt,
    required this.status,
    required this.label,
    required this.delivery,
    required this.address,
    required this.wantedTime,
    required this.total,
    required this.customerName,
    required this.customerPhone,
    required this.channel,
    required this.comment,
    required this.lines,
    required this.next,
  });

  factory Order.fromJson(Map<String, dynamic> json) {
    final customer = (json['customer'] as Map?) ?? const {};
    return Order(
      id: json['id'] as int,
      createdAt: localTime(json, 'created_at')!,
      status: json['status'] as String,
      label: (json['label'] as String?) ?? json['status'] as String,
      delivery: json['mode'] == 'delivery',
      address: (json['address'] as String?) ?? '',
      wantedTime: (json['wanted_time'] as String?) ?? '',
      total: json['total'] as int?,
      customerName: (customer['name'] as String?) ?? '',
      customerPhone: (customer['phone'] as String?) ?? '',
      channel: (json['channel'] as String?) ?? '',
      comment: (json['comment'] as String?) ?? '',
      lines: [
        for (final l in (json['lines'] as List? ?? const []))
          OrderLine((l as Map)['name'] as String, (l['quantity'] as int?) ?? 1, l['unit_price'] as int?),
      ],
      next: [
        for (final n in (json['next'] as List? ?? const []))
          OrderStep((n as Map)['status'] as String, n['label'] as String),
      ],
    );
  }

  final int id;
  final DateTime createdAt;

  /// new | accepted | sent | done | cancelled
  final String status;
  final String label;
  final bool delivery;
  final String address;
  final String wantedTime;

  /// Items and delivery, som; null when a price is not exact («от …»).
  final int? total;
  final String customerName;
  final String customerPhone;
  final String channel;
  final String comment;
  final List<OrderLine> lines;
  final List<OrderStep> next;

  bool get isOpen => next.isNotEmpty;

  @override
  List<Object?> get props => [
        id,
        createdAt,
        status,
        label,
        delivery,
        address,
        wantedTime,
        total,
        customerName,
        customerPhone,
        channel,
        comment,
        lines,
        next
      ];
}

/// A request: a question the AI handed to staff, a booking without a free slot, or a qualified lead.
/// One dialogue of «Разбор недели»: the AI answered, and the customer left with no booking, order or request
/// (joop/weekly_review.py). The owner writes how the AI should have answered, or marks the answer as fine.
class ReviewItem extends Equatable {
  const ReviewItem({
    required this.id,
    required this.at,
    required this.channel,
    required this.customer,
    required this.question,
    required this.kyrgyz,
    required this.lines,
  });

  factory ReviewItem.fromJson(Map<String, dynamic> json) => ReviewItem(
        id: json['id'] as int,
        at: localTime(json, 'at')!,
        channel: (json['channel'] as String?) ?? '',
        customer: (json['customer'] as String?) ?? '',
        question: (json['question'] as String?) ?? '',
        kyrgyz: (json['kyrgyz'] as bool?) ?? false,
        lines: [
          for (final l in (json['lines'] as List?) ?? const [])
            (((l as Map)['role'] as String?) ?? '', (l['text'] as String?) ?? ''),
        ],
      );

  /// The conversation's id: «Весь диалог» opens it.
  final int id;

  /// When the AI last answered.
  final DateTime at;
  final String channel;
  final String customer;

  /// The question the customer came with; in Kyrgyz when [kyrgyz].
  final String question;
  final bool kyrgyz;

  /// The last messages, oldest first: (customer | ai, text).
  final List<(String, String)> lines;

  @override
  List<Object?> get props => [id, at, channel, customer, question, kyrgyz, lines];
}

class Lead extends Equatable {
  const Lead({
    required this.id,
    required this.createdAt,
    required this.kind,
    required this.summary,
    required this.details,
    required this.customerName,
    required this.customerPhone,
    required this.channel,
    required this.done,
    required this.closedBy,
    this.conversationId,
  });

  factory Lead.fromJson(Map<String, dynamic> json) {
    final customer = (json['customer'] as Map?) ?? const {};
    return Lead(
      id: json['id'] as int,
      createdAt: localTime(json, 'created_at')!,
      kind: (json['kind'] as String?) ?? 'handoff',
      summary: (json['summary'] as String?) ?? '',
      details: (json['details'] as String?) ?? '',
      customerName: (customer['name'] as String?) ?? '',
      customerPhone: (customer['phone'] as String?) ?? '',
      channel: (json['channel'] as String?) ?? '',
      done: json['status'] == 'done',
      closedBy: (json['closed_by'] as String?) ?? '',
      conversationId: json['conversation_id'] as int?,
    );
  }

  final int id;
  final DateTime createdAt;

  /// handoff | request | lead | media | error
  final String kind;
  final String summary;
  final String details;
  final String customerName;
  final String customerPhone;
  final String channel;
  final bool done;
  final String closedBy;

  /// The dialogue the request came from; null for one made without a chat.
  final int? conversationId;

  String get kindLabel => S.current.leadKinds[kind] ?? S.current.leadKinds['handoff']!;

  @override
  List<Object?> get props =>
      [id, createdAt, kind, summary, details, customerName, customerPhone, channel, done, closedBy, conversationId];
}

/// A hotel room, a car or a banquet hall booked for dates: [checkIn, checkOut), one date for a hall.
class Stay extends Equatable {
  const Stay({
    required this.id,
    required this.room,
    required this.checkIn,
    required this.checkOut,
    required this.nights,
    required this.guests,
    required this.customerName,
    required this.customerPhone,
    required this.channel,
    required this.cancelled,
    this.conversationId,
    this.manual = false,
    this.test = false,
  });

  factory Stay.fromJson(Map<String, dynamic> json) => Stay(
        id: json['id'] as int,
        room: (json['room'] as String?) ?? '',
        checkIn: DateTime.parse(json['check_in'] as String),
        checkOut: DateTime.parse(json['check_out'] as String),
        nights: (json['nights'] as int?) ?? 1,
        guests: (json['guests'] as int?) ?? 1,
        customerName: (json['customer_name'] as String?) ?? '',
        customerPhone: (json['customer_phone'] as String?) ?? '',
        channel: (json['channel'] as String?) ?? '',
        cancelled: json['status'] == 'cancelled',
        conversationId: json['conversation_id'] as int?,
        manual: (json['manual'] as bool?) ?? false,
        test: (json['test'] as bool?) ?? false,
      );

  final int id;
  final String room;
  final DateTime checkIn;
  final DateTime checkOut;
  final int nights;
  final int guests;
  final String customerName;
  final String customerPhone;
  final String channel;
  final bool cancelled;
  final int? conversationId;

  /// Booked by staff from the app («Вручную»), not by the AI.
  final bool manual;

  /// Made in a test chat: it still holds real nights until cancelled.
  final bool test;

  @override
  List<Object?> get props => [
        id, room, checkIn, checkOut, nights, guests, customerName, customerPhone, channel, cancelled, conversationId,
        manual, test,
      ];
}

/// A room type (car, hall) and how many are free for all the chosen nights.
class FreeRoom extends Equatable {
  const FreeRoom({required this.id, required this.name, required this.capacity, required this.free});

  factory FreeRoom.fromJson(Map<String, dynamic> json) => FreeRoom(
        id: json['id'] as int,
        name: (json['name'] as String?) ?? '',
        capacity: (json['capacity'] as int?) ?? 0,
        free: (json['free'] as int?) ?? 0,
      );

  final int id;
  final String name;

  /// Guests per room; 0 = not limited.
  final int capacity;
  final int free;

  @override
  List<Object?> get props => [id, name, capacity, free];
}

class DialogueMessage extends Equatable {
  const DialogueMessage(
      {required this.id, required this.role, required this.text, required this.at, required this.author});

  factory DialogueMessage.fromJson(Map<String, dynamic> json) => DialogueMessage(
        id: json['id'] as int,
        role: json['role'] as String,
        text: json['text'] as String,
        at: localTime(json, 'created_at')!,
        author: (json['author'] as String?) ?? '',
      );

  final int id;

  /// customer | ai | staff
  final String role;
  final String text;
  final DateTime at;

  /// Who of the staff wrote a staff message.
  final String author;

  bool get fromCustomer => role == 'customer';

  @override
  List<Object?> get props => [id, role, text, at, author];
}

/// What the owner typed for a price-list row, as /api/mobile/services takes it.
class ServiceDraft {
  const ServiceDraft({required this.name, this.price = '', this.nameKy = '', this.note = ''});

  final String name;
  final String price;
  final String nameKy;
  final String note;

  Map<String, dynamic> toJson() => {'name': name, 'price': price, 'name_ky': nameKy, 'note': note};
}

/// A customer's dialogue with the business: the AI's answers, staff replies, and whether staff can answer now.
class Dialogue extends Equatable {
  const Dialogue({
    required this.id,
    required this.channel,
    required this.customerName,
    required this.customerPhone,
    required this.aiPaused,
    required this.replyBlocked,
    required this.messages,
    this.aiPausedUntil,
    this.takeoverMinutes = 720,
    this.quickReplies = const [],
  });

  factory Dialogue.fromJson(Map<String, dynamic> json) {
    final customer = (json['customer'] as Map?) ?? const {};
    return Dialogue(
      id: json['id'] as int,
      channel: (json['channel'] as String?) ?? '',
      customerName: (customer['name'] as String?) ?? '',
      customerPhone: (customer['phone'] as String?) ?? '',
      aiPaused: (json['ai_paused'] as bool?) ?? false,
      aiPausedUntil: localTime(json, 'ai_paused_until'),
      takeoverMinutes: (json['takeover_minutes'] as int?) ?? 720,
      quickReplies: [
        for (final r in (json['quick_replies'] as List? ?? const []))
          (title: (r as Map)['title'] as String, text: r['text'] as String),
      ],
      replyBlocked: (json['reply_blocked'] as String?) ?? '',
      messages: [
        for (final m in (json['messages'] as List? ?? const [])) DialogueMessage.fromJson(m as Map<String, dynamic>),
      ],
    );
  }

  final int id;
  final String channel;
  final String customerName;
  final String customerPhone;

  /// The AI stays out of this chat for a while after a staff reply.
  final bool aiPaused;

  /// Until when the AI stays out (local time); null when it answers.
  final DateTime? aiPausedUntil;

  /// How long each staff reply keeps the AI out, as the owner chose in the panel's settings.
  final int takeoverMinutes;

  /// The panel's «Готовые ответы», already filled for this customer.
  final List<({String title, String text})> quickReplies;

  /// Why staff cannot answer now (WhatsApp's and Instagram's 24 hours), from the server; empty when they can.
  final String replyBlocked;
  final List<DialogueMessage> messages;

  @override
  List<Object?> get props => [
        id,
        channel,
        customerName,
        customerPhone,
        aiPaused,
        replyBlocked,
        messages,
        aiPausedUntil,
        takeoverMinutes,
        quickReplies
      ];
}

/// A free time staff can book a customer into (GET /api/mobile/slots).
class FreeSlot extends Equatable {
  const FreeSlot(
      {required this.id,
      required this.start,
      required this.staffId,
      required this.staff,
      required this.seatsLeft,
      required this.seats});

  factory FreeSlot.fromJson(Map<String, dynamic> json) => FreeSlot(
        id: json['id'] as int,
        start: DateTime.parse(json['start_local'] as String),
        staffId: json['staff_id'] as int,
        staff: json['staff'] as String,
        seatsLeft: (json['seats_left'] as int?) ?? 1,
        seats: (json['seats'] as int?) ?? 1,
      );

  final int id;

  /// The business's local time, as bookings carry it.
  final DateTime start;
  final int staffId;
  final String staff;

  /// For a group class: places left of [seats].
  final int seatsLeft;
  final int seats;

  @override
  List<Object?> get props => [id, start, staffId, staff, seatsLeft, seats];
}

/// A day's takings (GET /api/mobile/cash): what was paid, by method, and visits that passed without a payment.
class CashDay extends Equatable {
  const CashDay(
      {required this.total,
      required this.byMethod,
      required this.visits,
      required this.unpaid,
      required this.monthTotal});

  factory CashDay.fromJson(Map<String, dynamic> json) => CashDay(
        total: json['total'] as int,
        byMethod: {for (final e in ((json['by_method'] as Map?) ?? const {}).entries) e.key as String: e.value as int},
        visits: (json['visits'] as int?) ?? 0,
        unpaid: [for (final r in (json['unpaid'] as List? ?? const [])) Booking.fromJson(r as Map<String, dynamic>)],
        monthTotal: ((json['month'] as Map?)?['total'] as int?) ?? 0,
      );

  final int total;
  final Map<String, int> byMethod;
  final int visits;
  final List<Booking> unpaid;
  final int monthTotal;

  @override
  List<Object?> get props => [total, byMethod, visits, unpaid, monthTotal];
}

/// Everything the business knows about one customer, assembled from bookings, orders and dialogues; staff add only a
/// note and tags.
class CustomerCard extends Equatable {
  const CustomerCard({
    required this.key,
    required this.name,
    required this.phone,
    required this.channels,
    required this.visits,
    required this.spendSom,
    required this.rating,
    required this.note,
    required this.tags,
    required this.upcoming,
    required this.bookings,
    required this.orders,
    this.stays = const [],
    this.stayKind = 'room',
    this.counts = 'visits',
    this.orderCount = 0,
  });

  factory CustomerCard.fromJson(Map<String, dynamic> json) => CustomerCard(
        key: json['key'] as String,
        name: (json['name'] as String?) ?? '',
        phone: (json['phone'] as String?) ?? '',
        channels: [for (final c in (json['channels'] as List? ?? const [])) c as String],
        visits: (json['visits'] as int?) ?? 0,
        spendSom: (json['spend_som'] as int?) ?? 0,
        rating: (json['rating'] as num?)?.toDouble(),
        note: (json['note'] as String?) ?? '',
        tags: [for (final t in (json['tags'] as List? ?? const [])) t as String],
        upcoming: json['upcoming'] == null ? null : Booking.fromJson(json['upcoming'] as Map<String, dynamic>),
        bookings: [
          for (final b in (json['bookings'] as List? ?? const [])) Booking.fromJson(b as Map<String, dynamic>)
        ],
        orders: [for (final o in (json['orders'] as List? ?? const [])) Order.fromJson(o as Map<String, dynamic>)],
        stays: [for (final st in (json['stays'] as List? ?? const [])) Stay.fromJson(st as Map<String, dynamic>)],
        stayKind: (json['stay_kind'] as String?) ?? 'room',
        counts: (json['counts'] as String?) ?? 'visits',
        orderCount: (json['order_count'] as int?) ?? 0,
      );

  final String key;
  final String name;
  final String phone;
  final List<String> channels;

  /// Visits whose time has come.
  final int visits;

  /// What the customer paid, or the price list where nothing was recorded, plus orders.
  final int spendSom;

  /// The average of the customer's ratings after visits; null when none.
  final double? rating;
  final String note;
  final List<String> tags;
  final Booking? upcoming;
  final List<Booking> bookings;
  final List<Order> orders;

  /// A hotel's, a yurt camp's, a car hire's or a hall's bookings of this customer: counted in [visits] once begun.
  final List<Stay> stays;

  /// room | yurt | car | hall: a hall shows one date, a car no guests.
  final String stayKind;

  /// What the sphere counts (`visits`, `orders` or ''), and the customer's orders that stand (not only the last 10).
  final String counts;
  final int orderCount;

  CustomerCard withNote(String note, List<String> tags) => CustomerCard(
      key: key,
      name: name,
      phone: phone,
      channels: channels,
      visits: visits,
      spendSom: spendSom,
      rating: rating,
      note: note,
      tags: tags,
      upcoming: upcoming,
      bookings: bookings,
      orders: orders,
      stays: stays,
      stayKind: stayKind,
      counts: counts,
      orderCount: orderCount);

  @override
  List<Object?> get props => [
        key, name, phone, channels, visits, spendSom, rating, note, tags, upcoming, bookings, orders, stays, stayKind,
        counts, orderCount,
      ];
}

/// A chat in the list (GET /api/mobile/conversations): who, where, the last message.
class ChatSummary extends Equatable {
  const ChatSummary({
    required this.id,
    required this.channel,
    required this.customerName,
    required this.customerPhone,
    required this.lastAt,
    required this.lastRole,
    required this.lastText,
    required this.aiPaused,
    required this.blocked,
  });

  factory ChatSummary.fromJson(Map<String, dynamic> json) {
    final customer = (json['customer'] as Map?) ?? const {};
    final last = json['last'] as Map?;
    return ChatSummary(
      id: json['id'] as int,
      channel: (json['channel'] as String?) ?? '',
      customerName: (customer['name'] as String?) ?? '',
      customerPhone: (customer['phone'] as String?) ?? '',
      lastAt: localTime(json, 'last_message_at')!,
      lastRole: (last?['role'] as String?) ?? '',
      lastText: (last?['text'] as String?) ?? '',
      aiPaused: (json['ai_paused'] as bool?) ?? false,
      blocked: (json['blocked'] as bool?) ?? false,
    );
  }

  final int id;
  final String channel;
  final String customerName;
  final String customerPhone;
  final DateTime lastAt;

  /// customer | ai | staff; empty for a chat without messages.
  final String lastRole;
  final String lastText;
  final bool aiPaused;
  final bool blocked;

  @override
  List<Object?> get props => [id, channel, customerName, customerPhone, lastAt, lastRole, lastText, aiPaused, blocked];
}

/// What the AI did lately (GET /api/mobile/ai-results): figures by key, only those the niche has, in server order.
class AiResults extends Equatable {
  const AiResults({required this.days, required this.figures});

  factory AiResults.fromJson(Map<String, dynamic> json) => AiResults(
        days: json['days'] as int,
        figures: {for (final e in (json['figures'] as Map).entries) e.key as String: e.value as int},
      );

  final int days;
  final Map<String, int> figures;

  @override
  List<Object?> get props => [days, figures];
}

/// One time in the day's schedule (GET /api/mobile/schedule).
class ScheduleSlot extends Equatable {
  const ScheduleSlot({
    required this.id,
    required this.start,
    required this.state,
    required this.seats,
    required this.taken,
    required this.customer,
  });

  factory ScheduleSlot.fromJson(Map<String, dynamic> json) => ScheduleSlot(
        id: json['id'] as int,
        start: DateTime.parse(json['start_local'] as String),
        state: json['state'] as String,
        seats: (json['seats'] as int?) ?? 1,
        taken: (json['taken'] as int?) ?? 0,
        customer: (json['customer'] as String?) ?? '',
      );

  final int id;
  final DateTime start;

  /// free | closed (staff closed it: the AI does not book it) | busy (marked so, without a booking) | booked
  final String state;
  final int seats;
  final int taken;
  final String customer;

  bool get isGroup => seats > 1;

  @override
  List<Object?> get props => [id, start, state, seats, taken, customer];
}

/// A person's times on the chosen day.
class SchedulePerson extends Equatable {
  const SchedulePerson({required this.id, required this.name, required this.fromAltegio, required this.slots});

  factory SchedulePerson.fromJson(Map<String, dynamic> json) => SchedulePerson(
        id: json['id'] as int,
        name: json['name'] as String,
        fromAltegio: (json['from_altegio'] as bool?) ?? false,
        slots: [for (final x in (json['slots'] as List? ?? const [])) ScheduleSlot.fromJson(x as Map<String, dynamic>)],
      );

  final int id;
  final String name;

  /// The schedule comes from Altegio and is changed there.
  final bool fromAltegio;
  final List<ScheduleSlot> slots;

  @override
  List<Object?> get props => [id, name, fromAltegio, slots];
}

/// What closing or opening changed; [bookings] are those left in closed times, to move or cancel.
class ScheduleChange {
  const ScheduleChange({required this.changed, required this.offered, required this.bookings});

  factory ScheduleChange.fromJson(Map<String, dynamic> json) => ScheduleChange(
        changed: (json['changed'] as int?) ?? 0,
        offered: (json['offered'] as int?) ?? 0,
        bookings: [
          for (final b in (json['bookings'] as List? ?? const [])) Booking.fromJson(b as Map<String, dynamic>)
        ],
      );

  final int changed;
  final int offered;
  final List<Booking> bookings;
}

/// A customer in the list (GET /api/mobile/customers).
class CustomerRow extends Equatable {
  const CustomerRow({
    required this.key,
    required this.name,
    required this.phone,
    required this.channels,
    required this.visits,
    required this.spendSom,
    required this.lastVisit,
    required this.tags,
    this.counts = 'visits',
    this.orderCount = 0,
    this.lastOrder,
  });

  factory CustomerRow.fromJson(Map<String, dynamic> json) => CustomerRow(
        key: json['key'] as String,
        name: (json['name'] as String?) ?? '',
        phone: (json['phone'] as String?) ?? '',
        channels: [for (final c in (json['channels'] as List? ?? const [])) c as String],
        visits: (json['visits'] as int?) ?? 0,
        spendSom: (json['spend_som'] as int?) ?? 0,
        lastVisit: json['last_visit_local'] == null ? null : DateTime.parse(json['last_visit_local'] as String),
        tags: [for (final t in (json['tags'] as List? ?? const [])) t as String],
        counts: (json['counts'] as String?) ?? 'visits',
        orderCount: (json['order_count'] as int?) ?? 0,
        lastOrder: localTime(json, 'last_order'),
      );

  final String key;
  final String name;
  final String phone;
  final List<String> channels;
  final int visits;
  final int spendSom;
  final DateTime? lastVisit;
  final List<String> tags;

  /// What the sphere counts, as the panel's list: `visits` (bookings, stays), `orders` (a shop, a water delivery)
  /// or '' (requests only). A shop's customer with two orders read «визитов: 0».
  final String counts;
  final int orderCount;

  /// When the last order that stands was placed, in the business's zone.
  final DateTime? lastOrder;

  /// The day the list shows beside the customer: the last visit, or the last order where orders are counted.
  DateTime? get lastDay => counts == 'orders' ? lastOrder : (counts == 'visits' ? lastVisit : null);

  @override
  List<Object?> get props => [key, name, phone, channels, visits, spendSom, lastVisit, tags, counts, orderCount, lastOrder];
}


/// One step of the panel's launch checklist («Запуск»), as /api/mobile/setup gives it.
class SetupStep extends Equatable {
  const SetupStep(
      {required this.key, required this.done, required this.title, required this.hint, this.panel = '', this.altegio = false});

  factory SetupStep.fromJson(Map<String, dynamic> json) => SetupStep(
        key: json['key'] as String,
        done: json['done'] as bool,
        title: json['title'] as String,
        hint: (json['hint'] as String?) ?? '',
        panel: (json['panel'] as String?) ?? '',
        altegio: (json['altegio'] as bool?) ?? false,
      );

  final String key;
  final bool done;
  final String title;
  final String hint;

  /// The panel's page for this step, for steps the app does not take itself.
  final String panel;

  /// The price list comes from the salon's Altegio: loaded in the panel, not typed in the app.
  final bool altegio;

  @override
  List<Object?> get props => [key, done, title, hint, panel, altegio];
}

/// Two of the owner's settings say different things to the AI (the server's joop/conflicts.py); fixed in the panel.
class SetupConflict extends Equatable {
  const SetupConflict({required this.text, this.panel = ''});

  factory SetupConflict.fromJson(Map<String, dynamic> json) =>
      SetupConflict(text: json['text'] as String, panel: (json['panel'] as String?) ?? '');

  final String text;
  final String panel;

  @override
  List<Object?> get props => [text, panel];
}

/// The owner's launch checklist, with the two steps the app takes: the Telegram bot and booking by link.
class SetupInfo extends Equatable {
  const SetupInfo({
    required this.steps,
    required this.botConnected,
    this.botUsername = '',
    this.pageAvailable = false,
    this.pageOn = false,
    this.pageWorks = false,
    this.pageWhy = '',
    this.pageUrl = '',
    this.pageQr = const [],
    this.notes = const [],
    this.onlineLabel = '',
    this.onlineOn = false,
    this.onlineTables = false,
    this.onlineUrl = '',
    this.onlineQr = const [],
    this.conflicts = const [],
  });

  factory SetupInfo.fromJson(Map<String, dynamic> json) {
    final telegram = (json['telegram'] as Map?) ?? const {};
    final page = (json['page_booking'] as Map?) ?? const {};
    final online = (json['online'] as Map?) ?? const {};
    return SetupInfo(
      steps: [for (final s in (json['steps'] as List? ?? const [])) SetupStep.fromJson(s as Map<String, dynamic>)],
      botConnected: (telegram['connected'] as bool?) ?? false,
      botUsername: (telegram['username'] as String?) ?? '',
      pageAvailable: (page['available'] as bool?) ?? false,
      pageOn: (page['on'] as bool?) ?? false,
      pageWorks: (page['works'] as bool?) ?? false,
      pageWhy: (page['why'] as String?) ?? '',
      pageUrl: (page['url'] as String?) ?? '',
      pageQr: [for (final r in (page['qr'] as List? ?? const [])) r as String],
      notes: [for (final n in (json['notes'] as List? ?? const [])) ((n as Map)['text'] as String, n['ok'] == true)],
      onlineLabel: (online['label'] as String?) ?? '',
      onlineOn: (online['on'] as bool?) ?? false,
      onlineTables: (online['tables'] as bool?) ?? false,
      onlineUrl: (online['url'] as String?) ?? '',
      onlineQr: [for (final r in (online['qr'] as List? ?? const [])) r as String],
      conflicts: [
        for (final c in (json['conflicts'] as List? ?? const [])) SetupConflict.fromJson(c as Map<String, dynamic>)
      ],
    );
  }

  final List<SetupStep> steps;
  final List<SetupConflict> conflicts;
  final bool botConnected;
  final String botUsername;
  final bool pageAvailable;
  final bool pageOn;

  /// On and taking bookings now (an open page, a working subscription).
  final bool pageWorks;

  /// Why not: page | niche | altegio | off | unpaid (joop/page_booking.py unavailable).
  final String pageWhy;
  final String pageUrl;

  /// The page's QR code: one string of 0/1 a row, without the quiet zone (the app draws it).
  final List<String> pageQr;

  /// The public page (prices, contacts, buttons into the chats; a cafe's QR menu): its name as the panel says it,
  /// whether it is open, whether guests order from it by table, its address and QR code.
  final String onlineLabel;
  final bool onlineOn;
  final bool onlineTables;
  final String onlineUrl;
  final List<String> onlineQr;

  /// What the server said about the last change, (text, good news).
  final List<(String, bool)> notes;

  int get done => steps.where((s) => s.done).length;

  @override
  List<Object?> get props => [steps, botConnected, botUsername, pageAvailable, pageOn, pageWorks, pageWhy, pageUrl, pageQr, notes, onlineLabel, onlineOn, onlineTables, onlineUrl, onlineQr, conflicts];
}


/// The business's contacts and opening hours, as /api/mobile/contacts gives them. `example`: fields still the
/// sign-up example's (address, phone, hours_text), which customers are not told.
class ContactsInfo extends Equatable {
  const ContactsInfo({
    this.address = '',
    this.phone = '',
    this.hoursText = '',
    this.workStart = '09:00',
    this.workEnd = '18:00',
    this.daysOff = const {},
    this.closedDates = '',
    this.bookedOnClosed = 0,
    this.example = const {},
    this.orders,
  });

  factory ContactsInfo.fromJson(Map<String, dynamic> json) => ContactsInfo(
        address: (json['address'] as String?) ?? '',
        phone: (json['phone'] as String?) ?? '',
        hoursText: (json['hours_text'] as String?) ?? '',
        workStart: (json['work_start'] as String?) ?? '09:00',
        workEnd: (json['work_end'] as String?) ?? '18:00',
        daysOff: {for (final d in (json['days_off'] as List? ?? const [])) d as int},
        closedDates: (json['closed_dates'] as String?) ?? '',
        bookedOnClosed: (json['booked_on_closed'] as int?) ?? 0,
        example: {for (final f in (json['example'] as List? ?? const [])) f as String},
        orders: json['orders'] == null ? null : OrderTerms.fromJson(json['orders'] as Map<String, dynamic>),
      );

  final String address;
  final String phone;
  final String hoursText;

  /// When bookable times start and end, HH:MM.
  final String workStart;
  final String workEnd;

  /// ISO weekdays: 1 = Monday ... 7 = Sunday.
  final Set<int> daysOff;

  /// Holidays and a vacation as the server shows them: «31.12.2026–02.01.2027, 08.03.2027».
  final String closedDates;

  /// After a save: bookings already on the closed dates.
  final int bookedOnClosed;
  final Set<String> example;

  /// The panel's «Заказы» card for a business that takes orders; null for others.
  final OrderTerms? orders;

  Map<String, dynamic> toJson() => {
        'address': address,
        'phone': phone,
        'hours_text': hoursText,
        'work_start': workStart,
        'work_end': workEnd,
        'days_off': (daysOff.toList()..sort()),
        'closed_dates': closedDates,
        if (orders != null) ...{
          'min_order': orders!.minOrder,
          'delivery_fee': orders!.deliveryFee,
          'free_delivery_from': orders!.freeDeliveryFrom,
        },
      };

  @override
  List<Object?> get props =>
      [address, phone, hoursText, workStart, workEnd, daysOff, closedDates, bookedOnClosed, example, orders];
}

/// What the system holds every order to, in som; 0 = not applied.
class OrderTerms extends Equatable {
  const OrderTerms({this.minOrder = 0, this.deliveryFee = 0, this.freeDeliveryFrom = 0, this.example = false});

  factory OrderTerms.fromJson(Map<String, dynamic> json) => OrderTerms(
        minOrder: (json['min_order'] as int?) ?? 0,
        deliveryFee: (json['delivery_fee'] as int?) ?? 0,
        freeDeliveryFrom: (json['free_delivery_from'] as int?) ?? 0,
        example: (json['example'] as bool?) ?? false,
      );

  final int minOrder;
  final int deliveryFee;
  final int freeDeliveryFrom;

  /// Still the sign-up example's sums: not applied to real customers' orders until changed.
  final bool example;

  @override
  List<Object?> get props => [minOrder, deliveryFee, freeDeliveryFrom, example];
}


/// One of the business's people (or tables, groups), as /api/mobile/staff gives them.
class Person extends Equatable {
  const Person({required this.id, required this.name, this.role = '', this.handles = '', this.capacity = 0,
      this.groupSize = 0, this.example = false, this.free = 0});

  factory Person.fromJson(Map<String, dynamic> json) => Person(
        id: json['id'] as int,
        name: json['name'] as String,
        role: (json['role'] as String?) ?? '',
        handles: (json['handles'] as String?) ?? '',
        capacity: (json['capacity'] as int?) ?? 0,
        groupSize: (json['group_size'] as int?) ?? 0,
        example: (json['example'] as bool?) ?? false,
        free: (json['free'] as int?) ?? 0,
      );

  final int id;
  final String name;
  final String role;

  /// What this person takes: the AI picks whom to book by it.
  final String handles;

  /// Seats of a table or hall (party-size niches), 0 = not relevant.
  final int capacity;

  /// Places in a group class, 0 = one booking a time.
  final int groupSize;

  /// Still the sign-up example: customers are not booked to them.
  final bool example;

  /// Free times ahead: 0 means the AI cannot book anyone to this person.
  final int free;

  Map<String, dynamic> toJson() =>
      {'name': name, 'role': role, 'handles': handles, 'capacity': capacity, 'group_size': groupSize};

  @override
  List<Object?> get props => [id, name, role, handles, capacity, groupSize, example, free];
}

/// The people screen: its title and item word by niche, which numbers it asks for, and the list.
class PeopleInfo extends Equatable {
  const PeopleInfo({required this.label, required this.item, required this.people, this.capacity = false,
      this.group = false, this.booking = false, this.workStart = '09:00', this.workEnd = '18:00', this.units = false,
      this.stayKind = ''});

  factory PeopleInfo.fromJson(Map<String, dynamic> json) => PeopleInfo(
        label: json['label'] as String,
        item: (json['item'] as String?) ?? '',
        capacity: (json['capacity'] as bool?) ?? false,
        group: (json['group'] as bool?) ?? false,
        booking: (json['booking'] as bool?) ?? false,
        workStart: (json['work_start'] as String?) ?? '09:00',
        workEnd: (json['work_end'] as String?) ?? '18:00',
        units: (json['units'] as bool?) ?? false,
        stayKind: (json['stay_kind'] as String?) ?? '',
        people: [for (final p in (json['staff'] as List? ?? const [])) Person.fromJson(p as Map<String, dynamic>)],
      );

  final String label;
  final String item;
  final bool capacity;
  final bool group;

  /// Customers book these people's time (not just ask for them by name).
  final bool booking;

  /// The business's hours: the default for opening free times.
  final String workStart;
  final String workEnd;
  final List<Person> people;

  /// Rooms of a type or cars of a model: how many there are is asked (`Person.groupSize`, from 1).
  final bool units;

  /// room | car | hall for a hotel, a car rental or a banquet hall; '' for people.
  final String stayKind;

  @override
  List<Object?> get props => [label, item, capacity, group, booking, workStart, workEnd, units, stayKind, people];
}

/// A receipt: what was left for work (or is made to order), for whom, and its status.
class Job extends Equatable {
  const Job({
    required this.id,
    required this.number,
    required this.item,
    required this.status,
    this.customerName = '',
    this.customerPhone = '',
    this.price = '',
    this.readyBy = '',
    this.note = '',
    this.readyNotified = false,
    this.example = false,
  });

  factory Job.fromJson(Map<String, dynamic> json) => Job(
        id: json['id'] as int,
        number: json['number'] as String,
        item: json['item'] as String,
        status: json['status'] as String,
        customerName: (json['customer_name'] as String?) ?? '',
        customerPhone: (json['customer_phone'] as String?) ?? '',
        price: (json['price'] as String?) ?? '',
        readyBy: (json['ready_by'] as String?) ?? '',
        note: (json['note'] as String?) ?? '',
        readyNotified: (json['ready_notified'] as bool?) ?? false,
        example: (json['example'] as bool?) ?? false,
      );

  final int id;
  final String number;
  final String item;

  /// accepted | in_progress | ready | issued | cancelled
  final String status;
  final String customerName;
  final String customerPhone;
  final String price;

  /// YYYY-MM-DD, or empty.
  final String readyBy;

  /// Shown to the customer, e.g. «ждём запчасть».
  final String note;

  /// The customer got the «готов» message.
  final bool readyNotified;

  /// A receipt of the sign-up example: the test chat knows it, real customers do not.
  final bool example;

  Map<String, dynamic> toJson() => {
        'number': number,
        'item': item,
        'customer_name': customerName,
        'customer_phone': customerPhone,
        'price': price,
        'ready_by': readyBy,
        'note': note,
      };

  @override
  List<Object?> get props => [id, number, item, status, customerName, customerPhone, price, readyBy, note, readyNotified, example];
}

/// The «Заказы в работе» list as /api/mobile/jobs returns it, with the niche's own field words.
class JobsInfo extends Equatable {
  const JobsInfo({
    required this.open,
    required this.done,
    this.delivered = false,
    this.nextNumber = '',
    this.itemLabel = '',
    this.itemHint = '',
    this.priceHint = '',
    this.noteHint = '',
  });

  factory JobsInfo.fromJson(Map<String, dynamic> json) {
    final words = (json['words'] as Map?) ?? const {};
    return JobsInfo(
      delivered: (json['delivered'] as bool?) ?? false,
      nextNumber: (json['next_number'] as String?) ?? '',
      itemLabel: (words['item_label'] as String?) ?? '',
      itemHint: (words['item_placeholder'] as String?) ?? '',
      priceHint: (words['price_placeholder'] as String?) ?? '',
      noteHint: (words['note_placeholder'] as String?) ?? '',
      open: [for (final j in (json['open'] as List? ?? const [])) Job.fromJson(j as Map<String, dynamic>)],
      done: [for (final j in (json['done'] as List? ?? const [])) Job.fromJson(j as Map<String, dynamic>)],
    );
  }

  /// Made to order and delivered (furniture): «готов» means the delivery day is agreed, not «можно забирать».
  final bool delivered;

  /// A free receipt number to offer for a new job.
  final String nextNumber;
  final String itemLabel;
  final String itemHint;
  final String priceHint;
  final String noteHint;

  /// Accepted, in work and ready; then issued and cancelled ones.
  final List<Job> open;
  final List<Job> done;

  @override
  List<Object?> get props => [delivered, nextNumber, itemLabel, itemHint, priceHint, noteHint, open, done];
}

/// A staff member's own login (the panel's «Доступ сотрудников»).
class StaffLogin extends Equatable {
  const StaffLogin({required this.id, required this.name, required this.login, this.active = true, this.staffId,
      this.staffName = '', this.lastLogin});

  factory StaffLogin.fromJson(Map<String, dynamic> json) => StaffLogin(
        id: json['id'] as int,
        name: json['name'] as String,
        login: json['login'] as String,
        active: (json['active'] as bool?) ?? true,
        staffId: json['staff_id'] as int?,
        staffName: (json['staff_name'] as String?) ?? '',
        lastLogin: DateTime.tryParse((json['last_login_local'] as String?) ?? ''),
      );

  final int id;
  final String name;
  final String login;
  final bool active;

  /// A master's login: only her bookings, customers and cash. Null: an administrator, who sees everything.
  final int? staffId;
  final String staffName;

  /// The business's local time of the last sign-in (panel or app), null when never.
  final DateTime? lastLogin;

  @override
  List<Object?> get props => [id, name, login, active, staffId, staffName, lastLogin];
}

/// The staff logins and what a new one can be linked to, as /api/mobile/accounts gives them.
class LoginsInfo extends Equatable {
  const LoginsInfo({required this.company, required this.users, this.minPassword = 8, this.masters = false,
      this.people = const []});

  factory LoginsInfo.fromJson(Map<String, dynamic> json) => LoginsInfo(
        company: json['company'] as String,
        minPassword: (json['min_password'] as int?) ?? 8,
        masters: (json['masters'] as bool?) ?? false,
        people: [
          for (final p in (json['people'] as List? ?? const []))
            (id: (p as Map)['id'] as int, name: p['name'] as String),
        ],
        users: [for (final u in (json['users'] as List? ?? const [])) StaffLogin.fromJson(u as Map<String, dynamic>)],
      );

  /// What staff type as the company login.
  final String company;
  final int minPassword;

  /// A login can be a master's (businesses whose customers book people's time).
  final bool masters;
  final List<({int id, String name})> people;
  final List<StaffLogin> users;

  @override
  List<Object?> get props => [company, minPassword, masters, people, users];
}
