import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import '../bloc/review_cubit.dart';
import '../core/api_client.dart';
import '../core/format.dart';
import '../core/strings.dart';
import '../data/models.dart';
import 'dialogue_screen.dart';
import 'theme.dart';

/// «Разбор недели»: the week's dialogues where the AI answered and the customer left with nothing. For each one the
/// owner writes how the AI should have answered (it becomes a frequent question, so the next customer gets that
/// answer) or marks the answer as fine; either way the dialogue leaves the list. The panel's «Вопросы» has the same.
class ReviewScreen extends StatelessWidget {
  const ReviewScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final s = S.current;
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(s.reviewTitle)),
      body: SafeArea(
        child: BlocBuilder<ReviewCubit, List<ReviewItem>?>(
          builder: (context, items) {
            if (items == null) return const Center(child: CircularProgressIndicator());
            if (items.isEmpty) {
              return Center(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text(s.reviewEmpty, key: const Key('review-empty'), textAlign: TextAlign.center),
                ),
              );
            }
            return ListView(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
              children: [
                Text(s.reviewIntro, style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.outline)),
                for (final item in items) _ReviewCard(key: ValueKey(item.id), item: item),
              ],
            );
          },
        ),
      ),
    );
  }
}

class _ReviewCard extends StatefulWidget {
  const _ReviewCard({super.key, required this.item});

  final ReviewItem item;

  @override
  State<_ReviewCard> createState() => _ReviewCardState();
}

class _ReviewCardState extends State<_ReviewCard> with AutomaticKeepAliveClientMixin {
  // a Kyrgyz question goes to its own field, as in the panel: the Russian wording is the owner's to write
  late final _question = TextEditingController(text: widget.item.kyrgyz ? '' : widget.item.question);
  late final _questionKy = TextEditingController(text: widget.item.kyrgyz ? widget.item.question : '');
  final _answer = TextEditingController();
  bool _busy = false;

  /// What the owner typed stays while the card is off screen. The list drops the state of a card scrolled away, and
  /// an answer written in the first card was gone after a look at the fourth; there are five cards at most.
  @override
  bool get wantKeepAlive => true;

  @override
  void dispose() {
    _question.dispose();
    _questionKy.dispose();
    _answer.dispose();
    super.dispose();
  }

  Future<void> _send({required bool teach}) async {
    final s = S.current;
    final messenger = ScaffoldMessenger.of(context);
    void say(String text) => messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(text)));
    if (teach && (_question.text.trim().isEmpty || _answer.text.trim().isEmpty)) {
      say(s.reviewNeedBoth);
      return;
    }
    final cubit = context.read<ReviewCubit>();
    setState(() => _busy = true);
    try {
      if (teach) {
        await cubit.teach(widget.item.id,
            question: _question.text.trim(), questionKy: _questionKy.text.trim(), answer: _answer.text.trim());
      } else {
        await cubit.ok(widget.item.id);
      }
      say(teach ? s.reviewSaved : s.reviewMarked); // the card is gone with the cubit's new list
    } on ApiException catch (e) {
      say(e.message);
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context); // AutomaticKeepAliveClientMixin: tells the list to keep this card
    final s = S.current;
    final theme = Theme.of(context);
    final item = widget.item;
    final who = item.customer.isEmpty ? channelName(item.channel) : item.customer;
    return Card(
      key: Key('review-${item.id}'),
      margin: const EdgeInsets.only(top: 12),
      elevation: 0,
      color: cardColor(theme.colorScheme),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(children: [
              Expanded(
                child: Text(
                    [formatDay(item.at), formatTime(item.at), channelName(item.channel), if (item.customer.isNotEmpty) item.customer]
                        .join(' · '),
                    style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.outline)),
              ),
              TextButton(
                onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute(builder: (_) => DialogueScreen(conversationId: item.id, title: who))),
                child: Text(s.reviewWholeChat),
              ),
            ]),
            Container(
              decoration:
                  BoxDecoration(border: Border(left: BorderSide(color: theme.colorScheme.outlineVariant, width: 3))),
              padding: const EdgeInsets.only(left: 10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final (role, text) in item.lines)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 2),
                      child: Text.rich(TextSpan(children: [
                        TextSpan(
                            text: '${role == 'customer' ? s.customerLabel : s.aiLabel}: ',
                            style: const TextStyle(fontWeight: FontWeight.w700)),
                        TextSpan(text: text),
                      ])),
                    ),
                ],
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              key: Key('review-question-${item.id}'),
              controller: _question,
              enabled: !_busy,
              minLines: 1,
              maxLines: 3, // a long question is read whole, not scrolled inside one line
              textCapitalization: TextCapitalization.sentences,
              decoration: InputDecoration(labelText: item.kyrgyz ? s.reviewQuestionRu : s.reviewQuestion),
            ),
            if (item.kyrgyz) ...[
              const SizedBox(height: 8),
              TextField(
                key: Key('review-question-ky-${item.id}'),
                controller: _questionKy,
                enabled: !_busy,
                minLines: 1,
                maxLines: 3,
                decoration: InputDecoration(labelText: s.reviewQuestionKy),
              ),
            ],
            const SizedBox(height: 8),
            TextField(
              key: Key('review-answer-${item.id}'),
              controller: _answer,
              enabled: !_busy,
              minLines: 1,
              maxLines: 4,
              textCapitalization: TextCapitalization.sentences,
              decoration: InputDecoration(labelText: s.reviewAnswer),
            ),
            const SizedBox(height: 8),
            Wrap(spacing: 8, runSpacing: 4, children: [
              FilledButton(
                key: Key('review-teach-${item.id}'),
                onPressed: _busy ? null : () => _send(teach: true),
                child: Text(s.reviewTeach),
              ),
              OutlinedButton(
                key: Key('review-ok-${item.id}'),
                onPressed: _busy ? null : () => _send(teach: false),
                child: Text(s.reviewOk),
              ),
            ]),
          ],
        ),
      ),
    );
  }
}
