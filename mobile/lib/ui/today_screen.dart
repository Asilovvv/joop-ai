import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import '../bloc/ai_results_cubit.dart';
import '../bloc/auth_bloc.dart';
import '../bloc/cash_cubit.dart';
import '../bloc/load_status.dart';
import '../bloc/review_cubit.dart';
import '../bloc/summary_cubit.dart';
import '../bloc/work_cubits.dart';
import '../core/browser.dart';
import '../core/clock.dart';
import '../core/format.dart';
import '../core/strings.dart';
import '../data/models.dart';
import 'booking_tile.dart';
import 'contacts_screen.dart';
import 'customer_screen.dart';
import 'deposit.dart';
import 'review_screen.dart';
import 'theme.dart';

/// Home: how many bookings today, tomorrow and this week, and who comes next.
class TodayScreen extends StatelessWidget {
  const TodayScreen({super.key, required this.onOpenBookings, this.onOpenWork, DateTime? today}) : _today = today;

  /// Opens the bookings tab on this day offset from today (0 = today, 1 = tomorrow).
  final void Function(int offset) onOpenBookings;

  /// Opens the business's own work list. Where nothing is booked for a time — a café's orders, a hotel's stays, an
  /// event agency's requests — «Сегодня» shows how many of those wait instead of the day's bookings.
  final VoidCallback? onOpenWork;

  final DateTime? _today;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final auth = context.watch<AuthBloc>().state;
    final account = auth is AuthSignedIn ? auth.account : null;
    return RefreshIndicator(
      onRefresh: () async {
        if (account != null && account.cash) context.read<CashCubit>().load();
        if (account != null && account.role != 'master') {
          context.read<AiResultsCubit>().load();
          context.read<ReviewCubit>().load();
        }
        if (account != null && !account.bookings) {
          // a list that failed to load is loaded again: refresh() only checks a list that is already there
          Future<void> again<T>(WorkState<T> state, Future<void> Function() load, Future<void> Function() refresh) =>
              state.status == LoadStatus.success ? refresh() : load();
          if (account.orders) {
            final c = context.read<OrdersCubit>();
            again(c.state, c.load, c.refresh);
          } else if (account.stays) {
            final c = context.read<StaysCubit>();
            again(c.state, c.load, c.refresh);
          } else if (account.leads) {
            final c = context.read<LeadsCubit>();
            again(c.state, c.load, c.refresh);
          }
        }
        await context.read<SummaryCubit>().load();
      },
      child: BlocBuilder<SummaryCubit, SummaryState>(
        builder: (context, state) {
          final summary = state.summary;
          final books = account?.bookings ?? true;
          return ListView(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 96), // room under the «Записать» button
            children: [
              Container(
                padding: const EdgeInsets.all(20),
                decoration: BoxDecoration(gradient: brandGradient, borderRadius: BorderRadius.circular(24)),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(account?.businessName ?? '',
                        style: theme.textTheme.titleLarge?.copyWith(color: Colors.white, fontWeight: FontWeight.w800)),
                    const SizedBox(height: 4),
                    Text(account == null ? '' : S.current.signedInAs(account.isOwner ? S.current.owner : account.who),
                        style: theme.textTheme.bodyMedium?.copyWith(color: Colors.white70)),
                    const SizedBox(height: 18),
                    if (books) ...[
                      Text(summary == null ? '…' : bookingsWord(summary.today),
                          key: const Key('today-count'),
                          style: theme.textTheme.headlineMedium
                              ?.copyWith(color: Colors.white, fontWeight: FontWeight.w900)),
                      Text(S.current.today, style: theme.textTheme.bodyLarge?.copyWith(color: Colors.white70)),
                    ] else if (account != null)
                      _WorkCount(account: account, today: _today ?? BusinessClock.today(), onTap: onOpenWork),
                  ],
                ),
              ),
              if (books) ...[
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(child: _Stat(S.current.tomorrow, summary?.tomorrow, () => onOpenBookings(1))),
                    const SizedBox(width: 12),
                    Expanded(child: _Stat(S.current.next7days, summary?.week, () => onOpenBookings(0))),
                  ],
                ),
              ],
              if (account != null && account.cash) _CashCard(onOpen: () => onOpenBookings(0)),
              if (summary?.holiday != null) _HolidayCard(hint: summary!.holiday!),
              if (summary != null && summary.deposits.isNotEmpty) ...[
                const SizedBox(height: 20),
                Text(S.current.depositsToCheck,
                    key: const Key('deposits-to-check'),
                    style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                const SizedBox(height: 8),
                for (final b in summary.deposits)
                  BookingTile(
                    booking: b,
                    showDay: true,
                    onDeposit: () => markDepositPaid(context, b),
                    onOpen: b.customerKey.isEmpty ? null : () => openCustomer(context, b),
                  ),
              ],
              if (books) ...[
                const SizedBox(height: 20),
                Text(S.current.nextVisit, style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                const SizedBox(height: 8),
              ] else
                const SizedBox(height: 8),
              if (state.status == LoadStatus.failure)
                _Message(state.error ?? S.current.loadFailed, retry: () => context.read<SummaryCubit>().load())
              else if (summary == null)
                const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator()))
              else if (books && summary.next == null)
                _Message(S.current.noBookings7days)
              else if (books)
                BookingTile(
                  booking: summary.next!,
                  showDay: true,
                  onOpen: summary.next!.customerKey.isEmpty ? null : () => openCustomer(context, summary.next!),
                ),
              if (account != null && account.role != 'master') ...[const _AiCard(), const _ReviewHint()],
            ],
          );
        },
      ),
    );
  }
}

/// The hero's line where nothing is booked for a time: new orders, today's stays or new requests — the first list the
/// business works from — and a tap that opens it.
class _WorkCount extends StatelessWidget {
  const _WorkCount({required this.account, required this.today, this.onTap});

  final Account account;
  final DateTime today;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    Widget line(Key key, String text) => InkWell(
          key: key,
          onTap: onTap,
          child: Row(children: [
            Flexible(
              child: Text(text,
                  style: theme.textTheme.headlineSmall?.copyWith(color: Colors.white, fontWeight: FontWeight.w900)),
            ),
            const Icon(Icons.chevron_right, color: Colors.white70),
          ]),
        );
    // «…» until the list is there: a «0» while it loads, or after it failed, would say nothing waits when something may
    if (account.orders) {
      return BlocBuilder<OrdersCubit, WorkState<Order>>(
          builder: (context, state) => line(const Key('today-orders'),
              state.status == LoadStatus.success ? S.current.newOrders(context.read<OrdersCubit>().newCount) : '…'));
    }
    if (account.stays) {
      return BlocBuilder<StaysCubit, WorkState<Stay>>(builder: (context, state) {
        if (state.status != LoadStatus.success) return line(const Key('today-stays'), '…');
        // a stay is on today from its first day up to the day it ends (a hall's banquet: that one day)
        final n = state.items
            .where((x) =>
                !x.cancelled &&
                !x.test &&
                !DateUtils.dateOnly(x.checkIn).isAfter(today) &&
                (DateUtils.dateOnly(x.checkOut).isAfter(today) || DateUtils.isSameDay(x.checkIn, today)))
            .length;
        return line(const Key('today-stays'), S.current.staysToday(n));
      });
    }
    if (account.leads) {
      return BlocBuilder<LeadsCubit, WorkState<Lead>>(
          builder: (context, state) => line(const Key('today-requests'),
              state.status == LoadStatus.success ? S.current.newLeads(context.read<LeadsCubit>().newCount) : '…'));
    }
    return const SizedBox.shrink();
  }
}

/// Today's takings, the month so far, and visits that passed without a payment (they open today's bookings).
class _CashCard extends StatelessWidget {
  const _CashCard({required this.onOpen});

  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = S.current;
    return BlocBuilder<CashCubit, CashState>(
      builder: (context, state) {
        final day = state.day;
        return Padding(
          padding: const EdgeInsets.only(top: 12),
          child: Card(
            elevation: 0,
            color: cardColor(theme.colorScheme),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
            child: InkWell(
              borderRadius: BorderRadius.circular(18),
              onTap: onOpen,
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(s.cashToday, style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.outline)),
                  const SizedBox(height: 2),
                  Text(day == null ? '…' : formatSom(day.total),
                      key: const Key('cash-today'),
                      style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w800)),
                  if (day != null) ...[
                    Text(s.monthTakings(formatSom(day.monthTotal)), style: theme.textTheme.bodySmall),
                    if (day.unpaid.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Text(s.unpaidVisits(day.unpaid.length),
                            style: TextStyle(color: theme.colorScheme.error, fontWeight: FontWeight.w600)),
                      ),
                  ],
                ]),
              ),
            ),
          ),
        );
      },
    );
  }
}

/// What the AI did in the last two weeks: the figures the panel's Сводка shows, those the niche has.
class _AiCard extends StatelessWidget {
  const _AiCard();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = S.current;
    return BlocBuilder<AiResultsCubit, AiResults?>(
      builder: (context, results) {
        if (results == null) return const SizedBox.shrink();
        final shown = results.figures.entries.where((e) => s.aiFigure(e.key, e.value).isNotEmpty).toList();
        return Padding(
          padding: const EdgeInsets.only(top: 12),
          child: Card(
            key: const Key('ai-results'),
            elevation: 0,
            color: cardColor(theme.colorScheme),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(s.aiResultsTitle(results.days),
                    style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                const SizedBox(height: 10),
                LayoutBuilder(
                  builder: (context, box) => Wrap(
                    runSpacing: 12,
                    children: [
                      for (final e in shown)
                        SizedBox(
                          width: (box.maxWidth - 1) / 2,
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Text('${e.value}',
                                style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w800)),
                            Text(s.aiFigure(e.key, e.value),
                                style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.outline)),
                          ]),
                        ),
                    ],
                  ),
                ),
              ]),
            ),
          ),
        );
      },
    );
  }
}

/// «Разбор недели»: how many of the week's dialogues the AI answered and lost wait to be read, and the way to them.
/// Nothing while there are none.
class _ReviewHint extends StatelessWidget {
  const _ReviewHint();

  @override
  Widget build(BuildContext context) {
    final s = S.current;
    final theme = Theme.of(context);
    return BlocBuilder<ReviewCubit, List<ReviewItem>?>(
      builder: (context, items) {
        if (items == null || items.isEmpty) return const SizedBox.shrink();
        final cubit = context.read<ReviewCubit>(); // the screen is pushed above this shell: it gets the same cubit
        return Card(
          key: const Key('review-hint'),
          margin: const EdgeInsets.only(top: 12),
          elevation: 0,
          color: cardColor(theme.colorScheme),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 8, 6),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(s.reviewTitle, style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                const SizedBox(height: 4),
                Padding(
                  padding: const EdgeInsets.only(right: 8),
                  child: Text(s.reviewLine(items.length), style: theme.textTheme.bodySmall),
                ),
                Align(
                  alignment: Alignment.centerRight,
                  child: TextButton(
                    key: const Key('review-open'),
                    onPressed: () => Navigator.of(context).push(MaterialPageRoute(
                        builder: (_) => BlocProvider.value(value: cubit, child: const ReviewScreen()))),
                    child: Text(s.reviewOpen),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat(this.label, this.value, this.onTap);

  final String label;
  final int? value;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      elevation: 0,
      color: cardColor(theme.colorScheme),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
      child: InkWell(
        borderRadius: BorderRadius.circular(18),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(value?.toString() ?? '…',
                  style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w800)),
              Text(label, style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.outline)),
            ],
          ),
        ),
      ),
    );
  }
}

class _Message extends StatelessWidget {
  const _Message(this.text, {this.retry});

  final String text;
  final VoidCallback? retry;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 24),
        child: Column(
          children: [
            Text(text, textAlign: TextAlign.center),
            if (retry != null) TextButton(onPressed: retry, child: Text(S.current.retry)),
          ],
        ),
      );
}

/// The panel's line about the end of the trial or paid month: yellow while the AI is about to stop, red once it has.
/// Public holidays in two weeks that are still open for booking: one tap opens «Контакты и часы» with the dates
/// ready to paste.
class _HolidayCard extends StatelessWidget {
  const _HolidayCard({required this.hint});

  final HolidayHint hint;

  @override
  Widget build(BuildContext context) {
    final s = S.current;
    final auth = context.watch<AuthBloc>().state;
    final account = auth is AuthSignedIn ? auth.account : null; // what closing the days does depends on the niche
    return Card(
      key: const Key('holiday-hint'),
      margin: const EdgeInsets.only(top: 12),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(s.holidaySoon(hint.name, hint.dates), style: const TextStyle(fontWeight: FontWeight.w700)),
            const SizedBox(height: 4),
            Text(
                account == null || account.bookings
                    ? s.holidayLine
                    : account.stays
                        ? s.holidayLineStays
                        : s.holidayLineOther,
                style: Theme.of(context).textTheme.bodySmall),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(
                key: const Key('holiday-close'),
                onPressed: () => Navigator.of(context)
                    .push(MaterialPageRoute(builder: (_) => ContactsScreen(closeDates: hint.dates))),
                child: Text(s.holidayClose),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// The owner gets the way to pay (the billing page in the browser); staff are asked to tell the owner.
class PeriodBanner extends StatelessWidget {
  const PeriodBanner({super.key, required this.line, this.browser = const Browser()});

  final PeriodLine line;
  final Browser browser;

  Future<void> _pay(BuildContext context) async {
    final url = line.payUrl!;
    final messenger = ScaffoldMessenger.of(context);
    if (await browser.open(url)) return;
    await Clipboard.setData(ClipboardData(text: url)); // no browser to hand it to: the owner pastes it themselves
    messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(S.current.payLinkCopied)));
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final background = line.stopped ? scheme.errorContainer : const Color(0xFFFFF1C2);
    final foreground = line.stopped ? scheme.onErrorContainer : const Color(0xFF5C4400);
    return Container(
      key: Key('period-${line.level}'),
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 12),
      decoration: BoxDecoration(color: background, borderRadius: BorderRadius.circular(16)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Icon(line.stopped ? Icons.error_outline : Icons.schedule, color: foreground),
          const SizedBox(width: 10),
          Expanded(child: Text(line.text, style: TextStyle(color: foreground, fontWeight: FontWeight.w600))),
        ]),
        if (line.payUrl != null)
          Align(
            alignment: Alignment.centerRight,
            child: FilledButton(key: const Key('period-pay'), onPressed: () => _pay(context), child: Text(S.current.goToPay)),
          )
        else if (line.askOwner)
          Padding(
            padding: const EdgeInsets.only(top: 6, left: 34),
            child: Text(S.current.tellOwner, key: const Key('period-ask-owner'), style: TextStyle(color: foreground)),
          ),
      ]),
    );
  }
}

/// Customers do not get the AI's answers now for a reason other than payment (that is [PeriodBanner]'s): the owner
/// switched it off in the panel, or the model fails for every business. Above every tab, as the period line.
class AiBanner extends StatelessWidget {
  const AiBanner({super.key, required this.state});

  final String state;

  @override
  Widget build(BuildContext context) {
    final down = state == 'down' || state == 'nokey';
    final scheme = Theme.of(context).colorScheme;
    final background = down ? scheme.errorContainer : const Color(0xFFFFF1C2);
    final foreground = down ? scheme.onErrorContainer : const Color(0xFF5C4400);
    return Container(
      key: Key('ai-$state'),
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
      decoration: BoxDecoration(color: background, borderRadius: BorderRadius.circular(16)),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Icon(down ? Icons.error_outline : Icons.pause_circle_outline, color: foreground),
        const SizedBox(width: 10),
        Expanded(
          child: Text(state == 'nokey' ? S.current.aiNoKeyLine : (down ? S.current.aiDownLine : S.current.aiOffLine),
              style: TextStyle(color: foreground, fontWeight: FontWeight.w600)),
        ),
      ]),
    );
  }
}
