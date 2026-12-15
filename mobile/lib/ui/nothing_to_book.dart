import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import '../bloc/auth_bloc.dart';
import '../core/strings.dart';
import 'people_screen.dart';

/// Where a picker of times is empty on every day: says why — the people are still the sign-up example, there are
/// none, or theirs have no time ahead — and leads to the section where times are opened.
///
/// Without it a new owner's first «Записать» read «no free time» for every day, and «Окна» was blank: nobody is
/// booked to the sign-up example, and nothing said so there. The same for «Забронировать» of a hotel, a car hire or
/// a banquet hall ([stays]): its rooms, cars or halls are the example's until the owner writes their own.
class NothingToBook extends StatelessWidget {
  const NothingToBook({super.key, required this.why, required this.onReturn, this.stays = false});

  /// `example`, `nobody` or `no_times`, as the server says it.
  final String why;

  /// Rooms, cars or halls booked by dates, not people booked for a time: the words differ.
  final bool stays;

  /// Called when the people's section closes: the times may have been opened there.
  final VoidCallback onReturn;

  @override
  Widget build(BuildContext context) {
    final auth = context.watch<AuthBloc>().state;
    // empty for a master and where people come from Altegio: they cannot open the section, so no button either
    final label = auth is AuthSignedIn ? auth.account.peopleLabel : '';
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(stays ? S.current.nothingToStay(why, label) : S.current.nothingToBook(why, label),
          key: const Key('nothing-to-book')),
      if (label.isNotEmpty)
        TextButton(
          key: const Key('open-people'),
          style: TextButton.styleFrom(padding: EdgeInsets.zero, alignment: Alignment.centerLeft),
          onPressed: () async {
            await Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => PeopleScreen(title: label)));
            onReturn();
          },
          child: Text(S.current.openSection(label)),
        ),
    ]);
  }
}
