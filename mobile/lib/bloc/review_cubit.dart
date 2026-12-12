import 'package:flutter_bloc/flutter_bloc.dart';

import '../core/api_client.dart';
import '../data/joop_repository.dart';
import '../data/models.dart';

/// «Разбор недели»: the dialogues left to read; null until loaded. A failed check keeps what is shown.
class ReviewCubit extends Cubit<List<ReviewItem>?> {
  ReviewCubit(this._repository) : super(null);

  final JoopRepository _repository;

  Future<void> load() async {
    try {
      emit(await _repository.review());
    } on ApiException {
      // keep the list already on screen
    }
  }

  /// How the AI should have answered: saved as a frequent question. Throws [ApiException] with the server's words.
  Future<void> teach(int id, {required String question, String questionKy = '', required String answer}) async =>
      emit(await _repository.reviewTeach(id, question: question, questionKy: questionKy, answer: answer));

  /// The AI's answer was fine. Throws [ApiException] with the server's words.
  Future<void> ok(int id) async => emit(await _repository.reviewOk(id));
}
