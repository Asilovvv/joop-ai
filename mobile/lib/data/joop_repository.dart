import 'package:shared_preferences/shared_preferences.dart';

import '../core/api_client.dart';
import '../core/clock.dart';
import 'models.dart';

/// Everything the app asks the Joop server. The token is kept on the device between launches.
class JoopRepository {
  JoopRepository(this._api);

  final ApiClient _api;

  static const _tokenKey = 'joop_token';
  static const _serverKey = 'joop_server';

  /// The server's signed note that this device has signed in to these accounts before. Kept after logout: with it,
  /// wrong passwords typed elsewhere cannot lock the owner out of the app.
  static const _knownKey = 'joop_known';

  String get server => _api.baseUrl;

  /// Restores the saved server address and token; null when there is no valid sign-in.
  Future<Account?> restore() async {
    final prefs = await SharedPreferences.getInstance();
    final server = prefs.getString(_serverKey);
    if (server != null) _api.baseUrl = server;
    final token = prefs.getString(_tokenKey);
    if (token == null) return null;
    _api.token = token;
    try {
      return Account.fromJson(await _api.get('/api/mobile/me') as Map<String, dynamic>);
    } on ApiException catch (e) {
      if (e.statusCode == 401) {
        await logout();
        return null;
      }
      rethrow;
    }
  }

  Future<Account> login(String company, String password, {String user = '', String? server}) async {
    final prefs = await SharedPreferences.getInstance();
    if (server != null) {
      _api.baseUrl = server;
      await prefs.setString(_serverKey, _api.baseUrl);
    }
    final data = await _api.post('/api/mobile/login',
        {'company': company, 'password': password, 'user': user, 'known': prefs.getString(_knownKey) ?? ''})
        as Map<String, dynamic>;
    _api.token = data['token'] as String;
    await prefs.setString(_tokenKey, _api.token!);
    await _keepKnown(prefs, data);
    return Account.fromJson(data);
  }

  Future<void> _keepKnown(SharedPreferences prefs, Map<String, dynamic> data) async {
    final known = data['known'];
    if (known is String && known.isNotEmpty) await prefs.setString(_knownKey, known);
  }

  /// What a business can be, for the sign-up form: (key, name) pairs and the trial's length in days.
  Future<(List<(String, String)>, int)> niches({String? server}) async {
    if (server != null) _api.baseUrl = server;
    final data = await _api.get('/api/mobile/niches') as Map<String, dynamic>;
    final list = [for (final n in data['niches'] as List) (n['key'] as String, n['label'] as String)];
    return (list, (data['trial_days'] as int?) ?? 0);
  }

  /// Signs a new business up, as the site's /signup does, and keeps the session like [login].
  /// Returns the account and the panel's setup address on this server. [other] is for «Другой бизнес» only:
  /// whether it books for a time, sells goods and delivers (the server picks the panel by these).
  Future<(Account, String)> signup({required String name, required String niche, required String phone,
      required String password, String contactName = '', String? server,
      ({bool time, bool goods, bool delivery})? other}) async {
    final prefs = await SharedPreferences.getInstance();
    if (server != null) {
      _api.baseUrl = server;
      await prefs.setString(_serverKey, _api.baseUrl);
    }
    final data = await _api.post('/api/mobile/signup', {
      'name': name, 'niche': niche, 'phone': phone, 'password': password, 'contact_name': contactName,
      if (other != null) ...{'other_time': other.time, 'other_goods': other.goods, 'other_delivery': other.delivery},
    }) as Map<String, dynamic>;
    _api.token = data['token'] as String;
    await prefs.setString(_tokenKey, _api.token!);
    await _keepKnown(prefs, data);
    return (Account.fromJson(data), '${_api.baseUrl}${data['setup_path'] ?? '/panel/setup'}');
  }

  Future<SetupInfo> setup() async => SetupInfo.fromJson(await _api.get('/api/mobile/setup') as Map<String, dynamic>);

  Future<SetupInfo> connectTelegram(String token) async =>
      SetupInfo.fromJson(await _api.post('/api/mobile/setup/telegram', {'token': token}) as Map<String, dynamic>);

  Future<SetupInfo> setPageBooking(bool on) async =>
      SetupInfo.fromJson(await _api.post('/api/mobile/setup/page-booking', {'on': on}) as Map<String, dynamic>);

  Future<List<DialogueMessage>> tryChat() async =>
      _tryMessages(await _api.get('/api/mobile/try') as Map<String, dynamic>);

  /// One message to the AI as a customer; the chat as it stands and what the server said (text, good news).
  Future<(List<DialogueMessage>, List<(String, bool)>)> trySend(String text) async {
    final data = await _api.post('/api/mobile/try', {'text': text}) as Map<String, dynamic>;
    return (
      _tryMessages(data),
      [for (final n in (data['notes'] as List? ?? const [])) ((n as Map)['text'] as String, n['ok'] == true)],
    );
  }

  /// «Новый диалог»: how many test bookings were cancelled.
  Future<int> tryReset() async =>
      ((await _api.post('/api/mobile/try/reset', const {}) as Map<String, dynamic>)['cancelled'] as int?) ?? 0;

  static List<DialogueMessage> _tryMessages(Map<String, dynamic> data) =>
      [for (final m in (data['messages'] as List? ?? const [])) DialogueMessage.fromJson(m as Map<String, dynamic>)];

  Future<ContactsInfo> contacts() async =>
      ContactsInfo.fromJson(await _api.get('/api/mobile/contacts') as Map<String, dynamic>);

  Future<ContactsInfo> saveContacts(ContactsInfo info) async =>
      ContactsInfo.fromJson(await _api.post('/api/mobile/contacts', info.toJson()) as Map<String, dynamic>);

  Future<PeopleInfo> people() async => PeopleInfo.fromJson(await _api.get('/api/mobile/staff') as Map<String, dynamic>);

  /// A new person when `id` is null; the list as it stands after.
  Future<PeopleInfo> savePerson(int? id, Person person) async => PeopleInfo.fromJson(
      await _api.post(id == null ? '/api/mobile/staff' : '/api/mobile/staff/$id', person.toJson()) as Map<String, dynamic>);

  /// Retired: bookings keep their person, free times and the person's login go.
  Future<PeopleInfo> deletePerson(int id) async =>
      PeopleInfo.fromJson(await _api.post('/api/mobile/staff/$id/delete') as Map<String, dynamic>);

  /// Free times for one person from tomorrow: how many were added (times already there are kept), and the list.
  Future<(int, PeopleInfo)> openWindows(int id, {required int days, required int step, required String start,
      required String end}) async {
    final data = await _api.post('/api/mobile/staff/$id/windows', {'days': days, 'step': step, 'start': start, 'end': end})
        as Map<String, dynamic>;
    return ((data['created'] as int?) ?? 0, PeopleInfo.fromJson(data));
  }

  Future<(int, PeopleInfo)> deletePeopleExample() async {
    final data = await _api.post('/api/mobile/staff/example/delete') as Map<String, dynamic>;
    return ((data['removed'] as int?) ?? 0, PeopleInfo.fromJson(data));
  }

  /// Staff logins (owner only).
  Future<LoginsInfo> logins() async =>
      LoginsInfo.fromJson(await _api.get('/api/mobile/accounts') as Map<String, dynamic>);

  /// A new login with the panel's rules; the server's refusal comes back as an ApiException.
  Future<LoginsInfo> addLogin({required String name, required String login, required String password, int? staffId}) async =>
      LoginsInfo.fromJson(await _api.post('/api/mobile/accounts',
          {'name': name, 'login': login, 'password': password, 'staff_id': staffId}) as Map<String, dynamic>);

  Future<LoginsInfo> setLoginActive(int id, bool active) async => LoginsInfo.fromJson(
      await _api.post('/api/mobile/accounts/$id/active', {'active': active}) as Map<String, dynamic>);

  Future<LoginsInfo> setLoginPassword(int id, String password) async => LoginsInfo.fromJson(
      await _api.post('/api/mobile/accounts/$id/password', {'password': password}) as Map<String, dynamic>);

  /// Receipts in work; `query` finds by number, phone, item or name.
  Future<JobsInfo> jobs({String query = ''}) async => JobsInfo.fromJson(
      await _api.get('/api/mobile/jobs', query: query.isEmpty ? null : {'q': query}) as Map<String, dynamic>);

  /// A receipt taken at the counter (its number given by the server when left empty), and the list after.
  Future<(Job, JobsInfo)> addJob(Job job) async {
    final data = await _api.post('/api/mobile/jobs', job.toJson()) as Map<String, dynamic>;
    return (Job.fromJson(data['job'] as Map<String, dynamic>), JobsInfo.fromJson(data));
  }

  /// A status, note, price or date changed; whether the customer was told it is ready (null: nothing to tell).
  Future<(bool?, JobsInfo)> changeJob(int id,
      {required String status, String note = '', String price = '', String readyBy = '', String query = ''}) async {
    final path = query.isEmpty ? '/api/mobile/jobs/$id' : '/api/mobile/jobs/$id?q=${Uri.encodeQueryComponent(query)}';
    final data = await _api.post(path, {'status': status, 'note': note, 'price': price, 'ready_by': readyBy})
        as Map<String, dynamic>;
    return (data['customer_told'] as bool?, JobsInfo.fromJson(data));
  }

  Future<(int, JobsInfo)> deleteJobsExample() async {
    final data = await _api.post('/api/mobile/jobs/example/delete') as Map<String, dynamic>;
    return ((data['removed'] as int?) ?? 0, JobsInfo.fromJson(data));
  }

  /// The public page on or off (a cafe's QR menu, a price page); off also stops booking by link, which lives on it.
  Future<SetupInfo> setOnline(bool on) async =>
      SetupInfo.fromJson(await _api.post('/api/mobile/setup/online', {'on': on}) as Map<String, dynamic>);

  Future<void> logout() async {
    _api.token = null;
    BusinessClock.reset();
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_tokenKey);
  }

  Future<Summary> summary() async =>
      Summary.fromJson(await _api.get('/api/mobile/summary') as Map<String, dynamic>);

  Future<List<Booking>> bookings(DateTime day) async {
    final data = await _api.get('/api/mobile/bookings', query: {'day': isoDay(day)}) as Map<String, dynamic>;
    return [for (final row in data['bookings'] as List) Booking.fromJson(row as Map<String, dynamic>)];
  }

  /// Cancels a booking; returns it, whether the customer was told in their chat, and whether staff should tell them
  /// (a visit ahead nobody could write to). A server from before `tell_yourself`: whenever nobody was told.
  Future<(Booking, bool, bool)> cancel(int bookingId) async {
    final data = await _api.post('/api/mobile/bookings/$bookingId/cancel') as Map<String, dynamic>;
    final told = (data['told'] as bool?) ?? false;
    return (Booking.fromJson(data['booking'] as Map<String, dynamic>), told, (data['tell_yourself'] as bool?) ?? !told);
  }

  /// Moves a booking to another free time; returns it and whether the customer was told in their chat.
  Future<(Booking, bool)> move(int bookingId, int slotId) async {
    final data = await _api.post('/api/mobile/bookings/$bookingId/move', {'slot_id': slotId}) as Map<String, dynamic>;
    return (Booking.fromJson(data['booking'] as Map<String, dynamic>), (data['told'] as bool?) ?? false);
  }

  /// Staff saw the prepayment; returns the booking and whether the customer was told in their chat.
  Future<(Booking, bool)> depositPaid(int bookingId) async {
    final data = await _api.post('/api/mobile/bookings/$bookingId/deposit', const {}) as Map<String, dynamic>;
    return (Booking.fromJson(data['booking'] as Map<String, dynamic>), (data['told'] as bool?) ?? false);
  }

  /// What the customer paid after the visit; amount 0 removes a payment recorded by mistake.
  Future<Booking> pay(int bookingId, int amount, String method) async {
    final data = await _api.post('/api/mobile/bookings/$bookingId/pay', {'amount': amount, 'method': method})
        as Map<String, dynamic>;
    return Booking.fromJson(data['booking'] as Map<String, dynamic>);
  }

  Future<CashDay> cash(DateTime day) async =>
      CashDay.fromJson(await _api.get('/api/mobile/cash', query: {'day': isoDay(day)}) as Map<String, dynamic>);

  /// The stop list: false and the AI stops offering it; true and it is on sale again.
  Future<Service> setAvailable(int serviceId, bool available) async {
    final data = await _api.post('/api/mobile/services/$serviceId/available', {'available': available}) as Map<String, dynamic>;
    return Service.fromJson(data['service'] as Map<String, dynamic>);
  }

  /// Customers, newest contact first; [query] is a name or phone, [tag] a tag staff gave. Returns those found
  /// (at most 100), how many there are, and every tag in use.
  Future<(List<CustomerRow>, int, List<String>)> customers({String query = '', String tag = ''}) async {
    final data = await _api.get('/api/mobile/customers', query: {
      if (query.isNotEmpty) 'q': query,
      if (tag.isNotEmpty) 'tag': tag,
    }) as Map<String, dynamic>;
    return (
      [for (final c in data['customers'] as List) CustomerRow.fromJson(c as Map<String, dynamic>)],
      (data['total'] as int?) ?? 0,
      [for (final t in (data['tags'] as List? ?? const [])) t as String],
    );
  }

  Future<CustomerCard> customer(String key) async {
    final data = await _api.get('/api/mobile/customers/${Uri.encodeComponent(key)}') as Map<String, dynamic>;
    return CustomerCard.fromJson(data['customer'] as Map<String, dynamic>);
  }

  /// Saves the card's note and tags (comma-separated); returns them as the server keeps them.
  Future<(String, List<String>)> saveNote(String key, String note, String tags) async {
    final data = await _api.post('/api/mobile/customers/${Uri.encodeComponent(key)}', {'note': note, 'tags': tags})
        as Map<String, dynamic>;
    return (data['note'] as String, [for (final t in data['tags'] as List) t as String]);
  }

  /// The day's times by person, and `why` when nobody has a time on any day: see [freeSlots].
  Future<(List<SchedulePerson>, String)> schedule(DateTime day) async {
    final data = await _api.get('/api/mobile/schedule', query: {'day': isoDay(day)}) as Map<String, dynamic>;
    return (
      [for (final p in data['staff'] as List) SchedulePerson.fromJson(p as Map<String, dynamic>)],
      (data['why'] as String?) ?? '',
    );
  }

  /// Closes one time, or opens a closed or busy one.
  Future<ScheduleChange> setSlotOpen(int slotId, bool open) async => ScheduleChange.fromJson(
      await _api.post('/api/mobile/schedule/slots/$slotId', {'open': open}) as Map<String, dynamic>);

  /// Closes a person's whole day (ill, on leave) or opens it again.
  Future<ScheduleChange> setDayOpen(int staffId, DateTime day, bool open) async => ScheduleChange.fromJson(await _api
      .post('/api/mobile/schedule/day', {'staff_id': staffId, 'day': isoDay(day), 'open': open}) as Map<String, dynamic>);

  /// The day's free times, and `why` when there is none on any day: `example` (the only people are the sign-up
  /// example, to whom nobody is booked), `nobody` (no people), `no_times` (theirs have no free time ahead).
  /// Empty when the day is simply full or off; an older server sends no reason at all.
  Future<(List<FreeSlot>, String)> freeSlots(DateTime day) async {
    final data = await _api.get('/api/mobile/slots', query: {'day': isoDay(day)}) as Map<String, dynamic>;
    return (
      [for (final row in data['slots'] as List) FreeSlot.fromJson(row as Map<String, dynamic>)],
      (data['why'] as String?) ?? '',
    );
  }

  /// A customer who phoned or walked in, booked into a free time by staff.
  Future<Booking> book({required int slotId, required String name, String phone = '', String service = ''}) async {
    final data = await _api.post('/api/mobile/bookings', {'slot_id': slotId, 'name': name, 'phone': phone, 'service': service})
        as Map<String, dynamic>;
    return Booking.fromJson(data['booking'] as Map<String, dynamic>);
  }

  Future<List<Order>> orders() async {
    final data = await _api.get('/api/mobile/orders') as Map<String, dynamic>;
    return [for (final row in data['orders'] as List) Order.fromJson(row as Map<String, dynamic>)];
  }

  /// Moves an order on; [OrderMove.customerTold] is false when the customer's channel would not take the message.
  Future<OrderMove> moveOrder(int orderId, String status) async {
    final data = await _api.post('/api/mobile/orders/$orderId/status', {'status': status}) as Map<String, dynamic>;
    return OrderMove(Order.fromJson(data['order'] as Map<String, dynamic>), data['customer_told'] as bool?,
        (data['why'] as String?) ?? '');
  }

  Future<List<Lead>> leads() async {
    final data = await _api.get('/api/mobile/leads') as Map<String, dynamic>;
    return [for (final row in data['leads'] as List) Lead.fromJson(row as Map<String, dynamic>)];
  }

  Future<Lead> closeLead(int leadId) async {
    final data = await _api.post('/api/mobile/leads/$leadId/done') as Map<String, dynamic>;
    return Lead.fromJson(data['lead'] as Map<String, dynamic>);
  }

  Future<List<Stay>> stays() async {
    final data = await _api.get('/api/mobile/stays') as Map<String, dynamic>;
    return [for (final row in data['stays'] as List) Stay.fromJson(row as Map<String, dynamic>)];
  }

  /// The room types (cars, halls) with how many are free for all of these dates, and `why` when there is nothing to
  /// book on any dates: `example` (the only ones are the sign-up example, which nobody is booked into) or `nobody`
  /// (there are none). Empty when rooms exist, free or taken; an older server sends no reason at all.
  Future<(List<FreeRoom>, String)> freeRooms(DateTime checkIn, DateTime checkOut) async {
    final data = await _api.get('/api/mobile/stays/rooms',
        query: {'check_in': isoDay(checkIn), 'check_out': isoDay(checkOut)}) as Map<String, dynamic>;
    return (
      [for (final row in data['rooms'] as List) FreeRoom.fromJson(row as Map<String, dynamic>)],
      (data['why'] as String?) ?? '',
    );
  }

  /// A guest who phoned or walked in, booked by staff with the AI's rules (dates, capacity, a free room each night).
  Future<Stay> newStay({
    required int roomId,
    required DateTime checkIn,
    required DateTime checkOut,
    required int guests,
    required String name,
    required String phone,
  }) async {
    final data = await _api.post('/api/mobile/stays', {
      'room_id': roomId,
      'check_in': isoDay(checkIn),
      'check_out': isoDay(checkOut),
      'guests': guests,
      'name': name.trim(),
      'phone': phone.trim(),
    }) as Map<String, dynamic>;
    return Stay.fromJson(data['stay'] as Map<String, dynamic>);
  }

  /// The room, car or hall is free again for those dates; the customer is told by staff, as in the panel.
  /// Cancels a stay; returns it, whether the customer was told in their chat, and whether staff should tell them (a
  /// stay not begun nobody could write to). A server from before `tell_yourself`: whenever nobody was told.
  Future<(Stay, bool, bool)> cancelStay(int stayId) async {
    final data = await _api.post('/api/mobile/stays/$stayId/cancel') as Map<String, dynamic>;
    final told = (data['told'] as bool?) ?? false;
    return (Stay.fromJson(data['stay'] as Map<String, dynamic>), told, (data['tell_yourself'] as bool?) ?? !told);
  }

  /// «Разбор недели»: the week's dialogues where the AI answered and the customer left with nothing.
  Future<List<ReviewItem>> review() async => _review(await _api.get('/api/mobile/review'));

  /// How the AI should have answered becomes a frequent question; what is left to read comes back.
  Future<List<ReviewItem>> reviewTeach(int id,
          {required String question, String questionKy = '', required String answer}) async =>
      _review(await _api.post('/api/mobile/review/$id',
          {'action': 'teach', 'question': question, 'question_ky': questionKy, 'answer': answer}));

  /// The AI answered this one well; what is left to read comes back.
  Future<List<ReviewItem>> reviewOk(int id) async =>
      _review(await _api.post('/api/mobile/review/$id', {'action': 'ok'}));

  List<ReviewItem> _review(dynamic data) => [
        for (final i in ((data as Map<String, dynamic>)['items'] as List?) ?? const [])
          ReviewItem.fromJson(i as Map<String, dynamic>),
      ];

  Future<AiResults> aiResults() async =>
      AiResults.fromJson(await _api.get('/api/mobile/ai-results') as Map<String, dynamic>);

  Future<List<ChatSummary>> chats({String query = ''}) async {
    final data = await _api.get('/api/mobile/conversations', query: query.isEmpty ? null : {'q': query}) as Map<String, dynamic>;
    return [for (final row in data['conversations'] as List) ChatSummary.fromJson(row as Map<String, dynamic>)];
  }

  Future<Dialogue> dialogue(int conversationId) async =>
      Dialogue.fromJson(await _api.get('/api/mobile/conversations/$conversationId') as Map<String, dynamic>);

  /// Staff take the chat over (the AI stays quiet for a day) or give it back to the AI.
  Future<Dialogue> switchAi(int conversationId, bool on) async => Dialogue.fromJson(
      await _api.post('/api/mobile/conversations/$conversationId/ai', {'on': on}) as Map<String, dynamic>);

  /// Answers the customer through their channel; the server says why when it cannot (422).
  Future<Dialogue> reply(int conversationId, String text) async => Dialogue.fromJson(
      await _api.post('/api/mobile/conversations/$conversationId/reply', {'text': text}) as Map<String, dynamic>);

  Future<List<Service>> services() async => _services(await _api.get('/api/mobile/services') as Map<String, dynamic>);

  /// A new row of the price list; the list as it stands after.
  Future<List<Service>> addService(ServiceDraft draft) async =>
      _services(await _api.post('/api/mobile/services', draft.toJson()) as Map<String, dynamic>);

  Future<List<Service>> updateService(int id, ServiceDraft draft) async =>
      _services(await _api.post('/api/mobile/services/$id', draft.toJson()) as Map<String, dynamic>);

  Future<List<Service>> deleteService(int id) async =>
      _services(await _api.post('/api/mobile/services/$id/delete') as Map<String, dynamic>);

  /// Every row still the sign-up example out at once: how many went, and the list after.
  Future<(int, List<Service>)> deleteExample() async {
    final data = await _api.post('/api/mobile/services/example/delete') as Map<String, dynamic>;
    return ((data['removed'] as int?) ?? 0, _services(data));
  }

  static List<Service> _services(Map<String, dynamic> data) =>
      [for (final row in data['services'] as List) Service.fromJson(row as Map<String, dynamic>)];
}

String isoDay(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

class OrderMove {
  const OrderMove(this.order, this.customerTold, this.why);

  final Order order;

  /// null: this step is not told to the customer; true: told; false: the channel did not take it ([why]).
  final bool? customerTold;
  final String why;
}
