import 'dart:async';

import 'package:dio/dio.dart';

import 'games_api.dart';

/// Keeps the list of open rooms fresh while the games home is visible: a long
/// poll on `GET /rooms` (like [RoomController] does for one room). A server
/// that sends no `token` cannot hold the request; the list is then read again
/// every [fallbackSeconds] seconds.
///
/// The server allows only a few waiting requests per user, so the owner calls
/// [stop] whenever another screen covers the games home or the app is paused.
/// Time is injectable ([delay]) so that tests need no real waiting.
class RoomsListController {
  RoomsListController({
    required GamesRepository repository,
    required this.groupId,
    required this.onAnswer,
    this.delay,
    this.pollSeconds = 20,
    this.fallbackSeconds = 15,
    int Function()? clock,
  }) : _repo = repository,
       _clock = clock ?? (() => DateTime.now().millisecondsSinceEpoch);

  final String groupId;

  /// Called with every fresh answer of the server.
  final void Function(RoomsAnswer answer) onAnswer;

  /// The `wait` of one poll.
  final int pollSeconds;

  /// The pause between two reads of a server without tokens.
  final int fallbackSeconds;

  final GamesRepository _repo;
  /// Replaces the wait between two requests (tests); null sleeps for real.
  final Future<void> Function(Duration)? delay;
  final int Function() _clock;

  /// The wait that runs now; [stop] ends it so that no timer outlives the
  /// screen.
  Timer? _sleepTimer;
  Completer<void>? _sleeping;

  Future<void> _sleep(Duration duration) {
    final custom = delay;
    if (custom != null) return custom(duration);
    final done = _sleeping = Completer<void>();
    _sleepTimer = Timer(duration, () {
      if (!done.isCompleted) done.complete();
    });
    return done.future;
  }

  /// The token of the list the screen shows; null reads the list at once.
  String? token;

  bool _active = false;
  bool _disposed = false;

  /// Changes whenever the loop is restarted or stopped; a loop of an older
  /// generation ends at its next step.
  int _generation = 0;
  CancelToken? _cancel;

  /// Whether the loop is running.
  bool get active => _active;

  bool _live(int generation) =>
      _active && !_disposed && generation == _generation;

  /// Starts (or restarts) the loop. Without a [token] the first read is a
  /// plain one, so that a list that changed while the screen was hidden is
  /// shown at once.
  void start({String? token}) {
    if (_disposed) return;
    _cancel?.cancel();
    _active = true;
    this.token = token;
    unawaited(_loop(++_generation));
  }

  /// Stops the loop and drops a waiting request.
  void stop() {
    _active = false;
    _generation++;
    _cancel?.cancel();
    _cancel = null;
    _sleepTimer?.cancel();
    _sleepTimer = null;
    // The loop that sleeps wakes up, sees its generation is over and ends.
    final sleeping = _sleeping;
    _sleeping = null;
    if (sleeping != null && !sleeping.isCompleted) sleeping.complete();
  }

  void dispose() {
    stop();
    _disposed = true;
  }

  Future<void> _loop(int generation) async {
    var failures = 0;
    while (_live(generation)) {
      final cancel = _cancel = CancelToken();
      final after = token;
      final sentAt = _clock();
      try {
        final answer = await _repo.roomsPoll(
          groupId,
          afterToken: after,
          wait: after == null ? 0 : pollSeconds,
          cancel: cancel,
        );
        if (!_live(generation)) return;
        failures = 0;
        if (answer == null) {
          // 204. A server that answers at once would be hammered otherwise.
          if (_clock() - sentAt < 500) {
            await _sleep(const Duration(seconds: 1));
          }
          continue;
        }
        token = answer.token;
        onAnswer(answer);
        // No token: this server cannot hold a request.
        if (answer.token == null) {
          await _sleep(Duration(seconds: fallbackSeconds));
        }
      } on GamesException catch (e) {
        if (!_live(generation)) return;
        failures++;
        // Not found: the group is gone for this account; do not insist.
        if (e.code == GamesErrors.notFound) return;
        await _sleep(_backoff(failures));
      }
    }
  }

  /// 1 s, doubling, at most 15 s: the list is not worth a tight loop.
  static Duration _backoff(int failures) {
    final shift = failures < 1 ? 0 : (failures - 1).clamp(0, 4);
    final seconds = (1 << shift).clamp(1, 15);
    return Duration(seconds: seconds);
  }
}
