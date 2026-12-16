import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/browser.dart';
import '../core/format.dart';
import '../core/phone_links.dart';
import '../core/strings.dart';
import '../data/models.dart';

/// Call or write a customer: the dialer with the number ready, a WhatsApp chat (with [text] ready to send, when
/// given) or the number copied. Where the phone can do neither, the number is copied and the owner is told so.
Future<void> showPhoneActions(BuildContext context, String phone, {String text = '', Browser browser = const Browser()}) {
  final s = S.current;
  final messenger = ScaffoldMessenger.of(context);
  final dial = dialNumber(phone), whatsApp = whatsAppUrl(phone, text: text);

  Future<void> copy() async {
    await Clipboard.setData(ClipboardData(text: dial.isEmpty ? phone : dial));
    messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(s.numberCopied)));
  }

  Future<void> run(BuildContext sheet, Future<bool> Function() action) async {
    Navigator.pop(sheet);
    if (!await action()) await copy();
  }

  return showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    builder: (sheet) => SafeArea(
      child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(24, 0, 24, 8),
          child: Text(formatPhone(phone), style: Theme.of(sheet).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
        ),
        if (dial.isNotEmpty)
          ListTile(
            key: const Key('phone-call'),
            leading: const Icon(Icons.call_outlined),
            title: Text(s.callCustomer),
            onTap: () => run(sheet, () => browser.dial(dial)),
          ),
        if (whatsApp != null)
          ListTile(
            key: const Key('phone-whatsapp'),
            leading: const Icon(Icons.chat_outlined),
            title: Text(s.writeWhatsApp),
            subtitle: text.isEmpty ? null : Text(text, maxLines: 2, overflow: TextOverflow.ellipsis),
            onTap: () => run(sheet, () => browser.open(whatsApp)),
          ),
        ListTile(
          key: const Key('phone-copy'),
          leading: const Icon(Icons.copy_outlined),
          title: Text(s.copyNumber),
          onTap: () {
            Navigator.pop(sheet);
            copy();
          },
        ),
        const SizedBox(height: 8),
      ]),
    ),
  );
}

/// A notice after a cancel or a move; with [tell], the customer nobody could tell is a tap away, the words ready for
/// WhatsApp, and the notice stays long enough to reach for it.
SnackBar tellSnackBar(BuildContext context, String text, TellCustomer? tell) => SnackBar(
      content: Text(text),
      duration: tell == null ? const Duration(seconds: 4) : const Duration(seconds: 10),
      action: tell == null
          ? null
          : SnackBarAction(
              key: const Key('snack-tell'),
              label: S.current.contactCustomer,
              onPressed: () => showPhoneActions(context, tell.phone, text: tell.text),
            ),
    );

/// A customer's phone among a card's tags: tapping it offers a call, WhatsApp or copying the number.
class PhoneChip extends StatelessWidget {
  const PhoneChip(this.phone, {super.key, this.browser = const Browser()});

  final String phone;
  final Browser browser;

  @override
  Widget build(BuildContext context) {
    final color = Theme.of(context).colorScheme.primary;
    final shown = formatPhone(phone);
    return Semantics(
      button: true,
      label: S.current.phoneActions(shown),
      excludeSemantics: true,
      child: Material(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(8),
        child: InkWell(
          key: const Key('phone-chip'),
          borderRadius: BorderRadius.circular(8),
          onTap: () => showPhoneActions(context, phone, browser: browser),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              Icon(Icons.call_outlined, size: 13, color: color),
              const SizedBox(width: 4),
              Flexible(child: Text(shown, style: TextStyle(color: color, fontSize: 12, fontWeight: FontWeight.w600))),
            ]),
          ),
        ),
      ),
    );
  }
}
