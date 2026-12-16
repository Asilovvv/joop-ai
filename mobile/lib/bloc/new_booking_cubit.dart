import 'package:equatable/equatable.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import '../core/api_client.dart';
import '../core/strings.dart';
import '../data/joop_repository.dart';
import '../data/models.dart';
import 'load_status.dart';

class NewBookingState extends Equatable {
  const NewBookingState({
    required this.day,
    this.status = LoadStatus.initial,
    this.slots = const [],
    this.why = '',
    this.selected,
    this.saving = false,
    this.error,
    this.booked,
  });

  final DateTime day;
  final LoadStatus status;
  final List<FreeSlot> slots;

  /// Why no day has a free time (`example`, `nobody`, `no_times`); empty when this day is simply full or off.
  final String why;
  final FreeSlot? selected;
  final bool saving;
  final String? error;

  /// Set once the booking is made; the screen closes with it.
  final Booking? booked;

  NewBookingState copyWith({
    DateTime? day,
    LoadStatus? status,
    List<FreeSlot>? slots,
    String? why,
    FreeSlot? Function()? selected,
    bool? saving,
    String? Function()? error,
    Booking? booked,
  }) =>
      NewBookingState(
        day: day ?? this.day,
        status: status ?? this.status,
        slots: slots ?? this.slots,
        why: why ?? this.why,
        selected: selected != null ? selected() : this.selected,
        saving: saving ?? this.saving,
        error: error != null ? error() : this.error,
        booked: booked ?? this.booked,
      );

  @override
  List<Object?> get props => [day, status, slots, why, selected, saving, error, booked];
}

/// Booking a customer who phoned or walked in: a day, one of its free times, the customer's name and phone.
class NewBookingCubit extends Cubit<NewBookingState> {
  NewBookingCubit(this._repository, DateTime day) : super(NewBookingState(day: DateTime(day.year, day.month, day.day)));

  final JoopRepository _repository;

  Future<void> showDay(DateTime day) async {
    final d = DateTime(day.year, day.month, day.day);
    emit(NewBookingState(day: d, status: LoadStatus.loading));
    try {
      final (slots, why) = await _repository.freeSlots(d);
      if (state.day != d) return; // another day was picked meanwhile
      emit(state.copyWith(status: LoadStatus.success, slots: slots, why: why));
    } on ApiException catch (e) {
      if (state.day != d) return;
      emit(state.copyWith(status: LoadStatus.failure, error: () => e.message));
    }
  }

  void choose(FreeSlot slot) => emit(state.copyWith(selected: () => slot, error: () => null));

  Future<void> book({required String name, String phone = '', String service = ''}) async {
    final slot = state.selected;
    if (slot == null || state.saving) return;
    if (name.trim().isEmpty) {
      emit(state.copyWith(error: () => S.current.nameNeeded));
      return;
    }
    emit(state.copyWith(saving: true, error: () => null));
    try {
      final booking =
          await _repository.book(slotId: slot.id, name: name.trim(), phone: phone.trim(), service: service.trim());
      emit(state.copyWith(saving: false, booked: booking));
    } on ApiException catch (e) {
      if (e.statusCode != 409) {
        emit(state.copyWith(saving: false, error: () => e.message)); // a mistyped phone: fix it and send again
        return;
      }
      // The time went meanwhile (the AI booked it): show the day as it is now, keep the typed fields.
      await showDay(state.day);
      emit(state.copyWith(error: () => e.message));
    }
  }

  /// Moves [booking] to the chosen time; the server tells the customer in their chat.
  Future<void> move(Booking booking) async {
    final slot = state.selected;
    if (slot == null || state.saving) return;
    emit(state.copyWith(saving: true, error: () => null));
    try {
      final (moved, telling) = await _repository.move(booking.id, slot.id);
      told = telling.told;
      tell = TellCustomer.from(telling, moved.customerPhone);
      emit(state.copyWith(saving: false, booked: moved));
    } on ApiException catch (e) {
      if (e.statusCode == 409 && !e.message.contains('Altegio')) await showDay(state.day); // the time went meanwhile
      emit(state.copyWith(saving: false, error: () => e.message));
    }
  }

  /// Whether the customer got the new time in their chat (after [move]).
  bool told = false;

  /// After [move] nobody could tell: the customer for staff to call or write, with the words ready.
  TellCustomer? tell;
}
