import 'package:bloc_test/bloc_test.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:joop_mobile/bloc/work_cubits.dart';
import 'package:joop_mobile/core/strings.dart';
import 'package:joop_mobile/data/joop_repository.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake_joop.dart';

/// After a stay is cancelled the notice says whether the guest heard of it in their chat or staff must call.
void main() {
  late JoopRepository repository;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    repository = FakeJoop(hotel: true).repository();
    await repository.login('uyut', 'secret-pass');
  });

  blocTest<StaysCubit, WorkState>(
    'a stay without a chat: staff tell the guest themselves',
    build: () => StaysCubit(repository, 'room'),
    act: (cubit) async {
      await cubit.load();
      await cubit.cancel(cubit.state.items.firstWhere((x) => x.id == 8));
    },
    skip: 3, // loading, loaded, busy
    expect: () => [
      isA<WorkState>()
          .having((s) => s.notice, 'notice',
              'Бронь отменена, номер на эти даты снова свободен. Гостю сообщите сами: написать из Joop нельзя.')
          .having((s) => s.tell?.text, 'the words to send', 'Здравствуйте! Это «Уют». Ваша бронь отменена.'),
    ],
  );

  blocTest<StaysCubit, WorkState>(
    'a second cancel of a stay (from another phone) asks nobody to tell anyone',
    build: () => StaysCubit(repository, 'room'),
    act: (cubit) async {
      await cubit.load();
      final stay = cubit.state.items.firstWhere((x) => x.id == 7);
      await cubit.cancel(stay);
      await cubit.cancel(stay);
    },
    skip: 5, // loading, loaded, busy, told, busy
    expect: () => [
      isA<WorkState>()
          .having((s) => s.notice, 'notice', 'Бронь отменена, номер на эти даты снова свободен.')
          .having((s) => s.tell, 'nobody to tell', isNull),
    ],
  );

  test('each kind in both languages: told, staff to tell, nothing to tell', () {
    expect(S.ru.stayCancelled('hall', told: true), 'Бронь отменена, зал на эту дату снова свободен. Клиенту написали в чат.');
    expect(S.ru.stayCancelled('car', tellYourself: true),
        'Бронь отменена, машина на эти даты снова свободна. Клиенту сообщите сами: написать из Joop нельзя.');
    expect(S.ru.stayCancelled('room'), 'Бронь отменена, номер на эти даты снова свободен.');
    expect(S.ky.stayCancelled('yurt', told: true), 'Брон жокко чыгарылды, боз үй бул күндөргө кайра бош. Конокко чатка жазылды.');
    expect(S.ky.stayCancelled('hall'), 'Брон жокко чыгарылды, зал бул күнгө кайра бош.');
  });
}
