import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import '../bloc/auth_bloc.dart';
import '../bloc/ai_results_cubit.dart';
import '../bloc/review_cubit.dart';
import '../bloc/bookings_bloc.dart';
import '../bloc/cash_cubit.dart';
import '../bloc/services_cubit.dart';
import '../bloc/summary_cubit.dart';
import '../bloc/work_cubits.dart';
import '../core/format.dart';
import '../core/strings.dart';
import '../data/joop_repository.dart';
import '../data/models.dart';
import 'bookings_screen.dart';
import 'chats_screen.dart';
import 'accounts_screen.dart';
import 'customers_screen.dart';
import 'jobs_screen.dart';
import 'language_button.dart';
import 'new_booking_screen.dart';
import 'new_stay_screen.dart';
import 'schedule_screen.dart';
import 'services_screen.dart';
import 'people_screen.dart';
import 'setup_screen.dart';
import 'today_screen.dart';
import 'work_screens.dart';

/// The signed-in app. Its tabs follow the business's niche, as the panel's menu does: a clinic has «Сегодня» and
/// «Записи», a cafe adds «Заказы», a shop has «Заказы» without bookings, a repair shop «В работе» (its receipts);
/// everyone but a master has «Заявки».
class HomeShell extends StatefulWidget {
  const HomeShell({super.key, required this.account, required this.today, this.poll = const Duration(seconds: 30)});

  final Account account;

  /// How often the open app checks for new bookings, orders and requests; zero turns it off (tests).
  final Duration poll;

  /// Today's date on the device; the server answers in the business's own time zone.
  final DateTime today;

  @override
  State<HomeShell> createState() => _HomeShellState();
}

enum _Tab { today, bookings, stays, orders, jobs, leads, prices }

class _HomeShellState extends State<HomeShell> with WidgetsBindingObserver {
  int _index = 0;
  Timer? _timer;

  late final JoopRepository _repository = context.read<JoopRepository>();
  late final SummaryCubit _summary = SummaryCubit(_repository);
  late final BookingsBloc _bookings = BookingsBloc(_repository, today: widget.today);
  late final OrdersCubit _orders = OrdersCubit(_repository);
  late final LeadsCubit _leads = LeadsCubit(_repository);
  late final StaysCubit _stays = StaysCubit(_repository, widget.account.stayKind);
  late final CashCubit _cash = CashCubit(_repository, widget.today);
  late final AiResultsCubit _aiResults = AiResultsCubit(_repository);
  late final ReviewCubit _review = ReviewCubit(_repository);
  late final ServicesCubit _services = ServicesCubit(_repository)..load();

  Account get _account => widget.account;

  @override
  void initState() {
    super.initState();
    _summary.load(); // also the line about the end of the trial or paid month, shown above every tab
    if (_account.bookings) _bookings.add(BookingsDayChanged(widget.today));
    if (_account.cash) _cash.load();
    if (_account.role != 'master') {
      _aiResults.load();
      _review.load(); // «Разбор недели»: the whole business's dialogues, like the AI's figures
    }
    if (_account.stays) _stays.load();
    if (_account.orders) _orders.load();
    if (_account.leads) _leads.load();
    WidgetsBinding.instance.addObserver(this);
    _startTimer();
  }

  void _startTimer() {
    _timer?.cancel();
    if (widget.poll > Duration.zero) _timer = Timer.periodic(widget.poll, (_) => _check());
  }

  /// Asks the server what changed: new orders and requests show a notice and the tabs' counters.
  void _check() {
    _summary.refresh();
    if (_account.bookings) _bookings.add(const BookingsPolled());
    if (_account.cash) _cash.load();
    if (_account.stays) _stays.refresh();
    if (_account.orders) _orders.refresh();
    if (_account.leads) _leads.refresh();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _check(); // back in the app: show what came in meanwhile
      _startTimer();
    } else if (state == AppLifecycleState.paused) {
      _timer?.cancel(); // no checks in the background
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    for (final c in [_summary, _orders, _leads, _stays, _services, _cash, _aiResults, _review]) {
      c.close();
    }
    _bookings.close();
    super.dispose();
  }

  List<_Tab> get _tabs => [
        if (_account.today) _Tab.today,
        if (_account.bookings) _Tab.bookings,
        if (_account.stays) _Tab.stays,
        if (_account.orders) _Tab.orders,
        if (_account.jobs) _Tab.jobs,
        if (_account.leads) _Tab.leads,
        _Tab.prices,
      ];

  Map<_Tab, String> get _titles => {
        _Tab.today: S.current.tabToday,
        _Tab.bookings: S.current.tabBookings,
        _Tab.stays: S.current.stayTitle(_account.stayKind),
        _Tab.orders: S.current.tabOrders,
        _Tab.jobs: S.current.tabJobs,
        _Tab.leads: S.current.tabLeads,
        _Tab.prices: S.current.tabPrices,
      };

  static const _icons = {
    _Tab.today: (Icons.today_outlined, Icons.today),
    _Tab.bookings: (Icons.event_note_outlined, Icons.event_note),
    _Tab.stays: (Icons.hotel_outlined, Icons.hotel),
    _Tab.orders: (Icons.shopping_bag_outlined, Icons.shopping_bag),
    _Tab.jobs: (Icons.receipt_long_outlined, Icons.receipt_long),
    _Tab.leads: (Icons.inbox_outlined, Icons.inbox),
    _Tab.prices: (Icons.sell_outlined, Icons.sell),
  };

  Widget _screen(_Tab tab) => switch (tab) {
        _Tab.today => TodayScreen(
            onOpenBookings: (offset) {
              _bookings.add(BookingsDayChanged(widget.today.add(Duration(days: offset))));
              setState(() => _index = _tabs.indexOf(_Tab.bookings));
            },
            // a café's orders, a hotel's stays, an agency's requests: the list «Сегодня» counts
            onOpenWork: () => setState(() => _index = _tabs.indexOf(_account.orders
                ? _Tab.orders
                : _account.stays
                    ? _Tab.stays
                    : _Tab.leads)),
            today: widget.today,
          ),
        _Tab.bookings => const BookingsScreen(),
        _Tab.stays => StaysScreen(kind: _account.stayKind),
        _Tab.orders => const OrdersScreen(),
        _Tab.jobs => const JobsScreen(),
        _Tab.leads => const LeadsScreen(),
        _Tab.prices => const ServicesScreen(),
      };

  String _navLabel(_Tab tab) => switch (tab) {
        _Tab.bookings => S.current.navBookings,
        _Tab.stays => S.current.navStays,
        _Tab.orders => S.current.navOrders,
        _Tab.jobs => S.current.navJobs,
        _Tab.leads => S.current.navLeads,
        _ => _titles[tab]!,
      };

  /// The tab's icon with a counter: orders nobody accepted, requests nobody closed.
  Widget _icon(_Tab tab, bool selected) {
    final icon = Icon(selected ? _icons[tab]!.$2 : _icons[tab]!.$1);
    Widget counted(int n) => n == 0 ? icon : Badge(label: Text('$n'), child: icon);
    return switch (tab) {
      _Tab.orders => BlocBuilder<OrdersCubit, WorkState<Order>>(builder: (context, _) => counted(_orders.newCount)),
      _Tab.leads => BlocBuilder<LeadsCubit, WorkState<Lead>>(builder: (context, _) => counted(_leads.newCount)),
      _ => icon,
    };
  }

  /// A customer phoned or walked in: book them, then show their day.
  Future<void> _newBooking(BuildContext context, _Tab from) async {
    final messenger = ScaffoldMessenger.of(context);
    final day = from == _Tab.bookings ? _bookings.state.day : widget.today;
    final booking = await Navigator.of(context).push<Booking>(MaterialPageRoute(
      builder: (_) => NewBookingScreen(day: day.isBefore(widget.today) ? widget.today : day, today: widget.today),
    ));
    if (booking == null || !mounted) return;
    _summary.load();
    _bookings.add(BookingsDayChanged(booking.start));
    setState(() => _index = _tabs.indexOf(_Tab.bookings));
    messenger.showSnackBar(SnackBar(
        content: Text(S.current
            .bookedNotice(booking.customerName, '${formatDay(booking.start)}, ${formatTime(booking.start)}'))));
  }

  Future<void> _newStay(BuildContext context) async {
    final messenger = ScaffoldMessenger.of(context);
    final stay = await Navigator.of(context).push<Stay>(MaterialPageRoute(
      builder: (_) => NewStayScreen(kind: _account.stayKind, today: widget.today),
    ));
    if (stay == null || !mounted) return;
    _stays.load();
    setState(() => _index = _tabs.indexOf(_Tab.stays)); // booked from «Сегодня»: show it among the stays
    final dates = _account.stayKind == 'hall'
        ? formatDay(stay.checkIn)
        : '${formatDay(stay.checkIn)} – ${formatDay(stay.checkOut)}';
    messenger.showSnackBar(SnackBar(content: Text(S.current.stayBooked(stay.customerName, '${stay.room}, $dates'))));
  }

  @override
  Widget build(BuildContext context) {
    final tabs = _tabs;
    return MultiBlocProvider(
      providers: [
        BlocProvider.value(value: _summary),
        BlocProvider.value(value: _bookings),
        BlocProvider.value(value: _orders),
        BlocProvider.value(value: _leads),
        BlocProvider.value(value: _stays),
        BlocProvider.value(value: _services),
        BlocProvider.value(value: _cash),
        BlocProvider.value(value: _aiResults),
        BlocProvider.value(value: _review),
      ],
      child: Builder(
        builder: (context) => Scaffold(
          appBar: AppBar(
            title: Text(_titles[tabs[_index]]!, style: const TextStyle(fontWeight: FontWeight.w800)),
            actions: [
              if (_account.role != 'master')
                IconButton(
                  key: const Key('open-chats'),
                  tooltip: S.current.chats,
                  icon: const Icon(Icons.forum_outlined),
                  onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const ChatsScreen())),
                ),
              const LanguageButton(),
              PopupMenuButton<VoidCallback>(
                key: const Key('app-menu'),
                tooltip: S.current.menu,
                onSelected: (action) => action(),
                itemBuilder: (_) => [
                  PopupMenuItem(
                    key: const Key('menu-customers'),
                    value: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const CustomersScreen())),
                    child: ListTile(leading: const Icon(Icons.people_outline), title: Text(S.current.customersTitle)),
                  ),
                  if (_account.role != 'master' && _account.bookings)
                    PopupMenuItem(
                      key: const Key('menu-schedule'),
                      value: () async {
                        final day = tabs[_index] == _Tab.bookings ? _bookings.state.day : widget.today;
                        await Navigator.of(context).push(MaterialPageRoute(
                          builder: (_) => ScheduleScreen(day: day, today: widget.today),
                        ));
                        _bookings.add(const BookingsPolled()); // the day may have changed meanwhile
                      },
                      child: ListTile(
                          leading: const Icon(Icons.event_available_outlined), title: Text(S.current.schedule)),
                    ),
                  if (_account.peopleLabel.isNotEmpty)
                    PopupMenuItem(
                      key: const Key('menu-people'),
                      value: () => Navigator.of(context)
                          .push(MaterialPageRoute(builder: (_) => PeopleScreen(title: _account.peopleLabel))),
                      child: ListTile(leading: const Icon(Icons.badge_outlined), title: Text(_account.peopleLabel)),
                    ),
                  if (_account.isOwner)
                    PopupMenuItem(
                      key: const Key('menu-accounts'),
                      value: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const AccountsScreen())),
                      child: ListTile(leading: const Icon(Icons.key_outlined), title: Text(S.current.accountsTitle)),
                    ),
                  if (_account.isOwner)
                    PopupMenuItem(
                      key: const Key('menu-setup'),
                      value: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SetupScreen())),
                      child: ListTile(leading: const Icon(Icons.rocket_launch_outlined), title: Text(S.current.setupTitle)),
                    ),
                  PopupMenuItem(
                    key: const Key('menu-sign-out'),
                    value: () => context.read<AuthBloc>().add(const AuthLogoutRequested()),
                    child: ListTile(leading: const Icon(Icons.logout), title: Text(S.current.signOut)),
                  ),
                ],
              ),
            ],
          ),
          body: Column(children: [
            // The panel's line on top of every page: the AI is about to stop, or has stopped, for payment. Above every
            // tab, as a shop, a hotel or a rental has no «Сегодня» and the owner may live in «Заявки».
            BlocBuilder<SummaryCubit, SummaryState>(
              buildWhen: (a, b) => a.summary?.period != b.summary?.period,
              builder: (context, state) {
                final line = state.summary?.period;
                return line == null
                    ? const SizedBox.shrink()
                    : Padding(padding: const EdgeInsets.fromLTRB(12, 8, 12, 0), child: PeriodBanner(line: line));
              },
            ),
            // The same place says when customers are not answered for another reason: the owner's switch, or a
            // model failing for everyone, or a server without its model key (then their messages come as leads).
            BlocBuilder<SummaryCubit, SummaryState>(
              buildWhen: (a, b) => a.summary?.ai != b.summary?.ai,
              builder: (context, state) {
                final ai = state.summary?.ai;
                return ai == 'off' || ai == 'down' || ai == 'nokey'
                    ? Padding(padding: const EdgeInsets.fromLTRB(12, 8, 12, 0), child: AiBanner(state: ai!))
                    : const SizedBox.shrink();
              },
            ),
            Expanded(child: IndexedStack(index: _index, children: [for (final t in tabs) _screen(t)])),
          ]),
          floatingActionButton: _account.bookings && (tabs[_index] == _Tab.today || tabs[_index] == _Tab.bookings)
              ? FloatingActionButton.extended(
                  key: const Key('new-booking'),
                  onPressed: () => _newBooking(context, tabs[_index]),
                  icon: const Icon(Icons.add),
                  label: Text(S.current.bookAction),
                )
              : _account.stays && (tabs[_index] == _Tab.stays || tabs[_index] == _Tab.today) // a guest phoned
                  ? FloatingActionButton.extended(
                      key: const Key('new-stay'),
                      onPressed: () => _newStay(context),
                      icon: const Icon(Icons.add),
                      label: Text(S.current.newStay),
                    )
                  : null,
          // a bar needs two tabs at least (a login with one section left has nothing to switch between)
          bottomNavigationBar: tabs.length < 2
              ? null
              : NavigationBar(
                  selectedIndex: _index,
                  onDestinationSelected: (i) => setState(() => _index = i),
                  destinations: [
                    for (final t in tabs)
                      NavigationDestination(icon: _icon(t, false), selectedIcon: _icon(t, true), label: _navLabel(t)),
                  ],
                ),
        ),
      ),
    );
  }
}
