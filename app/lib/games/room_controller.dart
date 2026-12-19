import 'dart:async';
import 'dart:math' as math;

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:uuid/uuid.dart';

import 'game_models.dart';
import 'games_api.dart';

/// What a room screen shows.
@immutable
class RoomState {
  const RoomState({
    this.room,
    this.offline = false,
    this.gone = false,
    this.busy = 0,
  });

  /// The newest room seen; null until the first answer.
  final Room? room;

  /// The last poll failed; the loop keeps trying.
  final bool offline;

  /// The room does not exist (any more) for this phone.
  final bool gone;

  /// Operations of this phone that are still running.
  final int busy;

  RoomState copyWith({
    Room? room,
    bool? offline,
    bool? gone,
    int? busy,
  }) => RoomState(
    room: room ?? this.room,
    offline: offline ?? this.offline,
    gone: gone ?? this.gone,
    busy: busy ?? this.busy,
  );
}

/// Keeps one room fresh: a long poll while the screen is visible, a
/// countdown that asks again when a deadline passes, and actions that are
/// repeated with the same id after a network failure.
///
/// Time is injectable ([clock], [delay]) so that tests need no real waiting.
class RoomController extends ChangeNotifier {
  RoomController({
    required GamesRepository repository,
    required this.groupId,
    required this.roomId,
    int Function()? clock,
    String Function()? newId,
    Future<void> Function(Duration)? delay,
    this.pollSeconds = 20,
    this.maxActionAttempts = 6,
  }) : _repo = repository,
       _clock = clock ?? (() => DateTime.now().millisecondsSinceEpoch),
       _newId = newId ?? const Uuid().v4,
       _delay = delay ?? Future<void>.delayed;

  final String groupId;
  final String roomId;

  /// The `wait` of one poll.
  final int pollSeconds;
  final int maxActionAttempts;

  final GamesRepository _repo;
  final int Function() _clock;
  final String Function() _newId;
  final Future<void> Function(Duration) _delay;

  RoomState _state = const RoomState();
  RoomState get state => _state;
  Room? get room => _state.room;

  bool _active = false;
  bool _disposed = false;

  /// Changes whenever the loop is restarted or stopped; a loop of an older
  /// generation ends at its next step.
  int _generation = 0;
  CancelToken? _token;
  Timer? _countdown;

  /// Server time minus local time, in milliseconds.
  int _offset = 0;

  /// The server's time now, by the local clock and the last correction.
  int serverNow() => _clock() + _offset;

  /// Milliseconds until [deadline]; never below zero.
  int remainingMs(int? deadline) {
    if (deadline == null) return 0;
    final left = deadline - serverNow();
    return left < 0 ? 0 : left;
  }

  /// Delay before retry number [failures] (1 based): 0.5 s, doubling, at
  /// most 10 s.
  static Duration backoff(int failures) {
    final shift = math.min(math.max(failures - 1, 0), 10);
    return Duration(milliseconds: math.min(500 * (1 << shift), 10000));
  }

  bool _live(int generation) =>
      _active && !_disposed && generation == _generation;

  void _emit(RoomState next) {
    if (_disposed) return;
    _state = next;
    notifyListeners();
  }

  /// Starts (or restarts) the poll loop; call it when the screen is visible.
  void start() {
    if (_disposed) return;
    _active = true;
    _restart(full: true);
  }

  /// Stops the loop; call it when the screen is hidden or in the background.
  void stop() {
    _active = false;
    _generation++;
    _token?.cancel();
    _token = null;
    _countdown?.cancel();
    _countdown = null;
  }

  @override
  void dispose() {
    stop();
    _disposed = true;
    super.dispose();
  }

  void _restart({required bool full}) {
    _generation++;
    _token?.cancel();
    unawaited(_loop(_generation, full: full));
  }

  Future<void> _loop(int generation, {required bool full}) async {
    var failures = 0;
    var first = full;
    while (_live(generation)) {
      final token = _token = CancelToken();
      final known = room?.rev;
      // A plain read first (also after a pause): it makes the server judge
      // any deadline that has passed.
      final afterRev = first ? null : known;
      first = false;
      final sentAt = _clock();
      try {
        final fresh = await _repo.room(
          groupId,
          roomId,
          afterRev: afterRev,
          wait: afterRev == null ? 0 : pollSeconds,
          cancel: token,
        );
        if (!_live(generation)) return;
        failures = 0;
        if (_state.offline) _emit(_state.copyWith(offline: false));
        if (fresh == null) {
          // 204. A server that answers at once would be hammered otherwise.
          if (_clock() - sentAt < 500) {
            await _delay(const Duration(seconds: 1));
          }
          continue;
        }
        // After a wait the answer was made just before it arrived.
        _accept(fresh, sentAt: afterRev == null ? sentAt : _clock());
      } on GamesException catch (e) {
        if (!_live(generation)) return;
        if (e.code == GamesErrors.notFound) {
          _emit(_state.copyWith(gone: true));
          return;
        }
        failures++;
        if (!_state.offline) _emit(_state.copyWith(offline: true));
        await _delay(backoff(failures));
      }
    }
  }

  /// Takes an answer: corrects the clock, keeps only a newer revision.
  void _accept(Room fresh, {required int sentAt}) {
    final received = _clock();
    // Half of the round trip is the best guess for the way back.
    if (fresh.now > 0) {
      _offset = fresh.now - (sentAt + (received - sentAt) ~/ 2);
    }
    final current = room;
    if (current == null || fresh.rev > current.rev) {
      _emit(_state.copyWith(room: fresh));
    }
    _scheduleCountdown();
  }

  void _scheduleCountdown() {
    _countdown?.cancel();
    _countdown = null;
    final deadline = room?.deadline;
    if (deadline == null || !_active || _disposed) return;
    final left = deadline - serverNow();
    // Already over by our clock but the server has not moved on: ask again
    // slowly instead of in a tight loop.
    final ms = left > 0 ? left + 250 : 1500;
    _countdown = Timer(Duration(milliseconds: ms), _onCountdownEnd);
  }

  void _onCountdownEnd() {
    if (!_active || _disposed) return;
    _restart(full: true);
  }

  /// Reads the room again now.
  void refresh() {
    if (_active) _restart(full: true);
  }

  /// Runs one operation of this phone and takes the room it answers.
  /// Returns null on success, else the error.
  Future<GamesException?> run(Future<Room> Function() call) async {
    _emit(_state.copyWith(busy: _state.busy + 1));
    final sentAt = _clock();
    try {
      final fresh = await call();
      _accept(fresh, sentAt: sentAt);
      return null;
    } on GamesException catch (e) {
      if (e.code == GamesErrors.notFound) _emit(_state.copyWith(gone: true));
      return e;
    } finally {
      _emit(_state.copyWith(busy: _state.busy - 1));
    }
  }

  /// Sends an action of [playerId]. A network failure repeats the request
  /// with the SAME `action_id` (the server then changes nothing twice).
  /// [quiet] does not count as busy (drafts).
  Future<GamesException?> act(
    String playerId,
    String type, {
    Map<String, Object?> data = const {},
    bool quiet = false,
  }) async {
    final actionId = _newId();
    if (!quiet) _emit(_state.copyWith(busy: _state.busy + 1));
    try {
      for (var attempt = 1; ; attempt++) {
        final sentAt = _clock();
        try {
          final fresh = await _repo.action(
            groupId,
            roomId,
            actionId: actionId,
            playerId: playerId,
            type: type,
            data: data,
          );
          _accept(fresh, sentAt: sentAt);
          return null;
        } on GamesException catch (e) {
          if (e.code == GamesErrors.notFound) {
            _emit(_state.copyWith(gone: true));
            return e;
          }
          if (!e.retryable || attempt >= maxActionAttempts || _disposed) {
            return e;
          }
          await _delay(backoff(attempt));
          if (_disposed) return e;
        }
      }
    } finally {
      if (!quiet) _emit(_state.copyWith(busy: _state.busy - 1));
    }
  }

  /// Joins with [playerIds]; null lets the server take the caller alone.
  Future<GamesException?> join(List<String>? playerIds) =>
      run(() => _repo.join(groupId, roomId, playerIds: playerIds));

  Future<GamesException?> addGuest(String name, String band) => run(
    () => _repo.addGuest(groupId, roomId, name: name, band: band),
  );

  /// Takes one player of this phone out; the poll brings the new room.
  Future<GamesException?> removePlayer(String playerId) async {
    try {
      await _repo.leave(groupId, roomId, playerIds: [playerId]);
      return null;
    } on GamesException catch (e) {
      return e;
    }
  }

  Future<GamesException?> patchPlayer(
    String playerId,
    Map<String, Object?> changes,
  ) => run(() => _repo.patchPlayer(groupId, roomId, playerId, changes));

  Future<GamesException?> startGame() =>
      run(() => _repo.start(groupId, roomId));

  Future<GamesException?> again() => run(() => _repo.again(groupId, roomId));

  /// Leaves with every player of this phone.
  Future<GamesException?> leave() async {
    try {
      await _repo.leave(groupId, roomId);
      return null;
    } on GamesException catch (e) {
      return e;
    }
  }

  /// Host only: deletes the room.
  Future<GamesException?> closeRoom() async {
    try {
      await _repo.close(groupId, roomId);
      return null;
    } on GamesException catch (e) {
      return e;
    }
  }
}
