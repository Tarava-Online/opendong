/// The open connection of the built-in receiver's instant mode (ADR-0013). Runs
/// without the app, so nothing here may import the API client or the session.
///
/// A frame only says when to poll. Its content is not used or trusted: the
/// messages are read and checked by the poller.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'builtin_store.dart';

/// Frames above this are ignored.
const maxFrameBytes = 16 * 1024;

const _connectTimeout = Duration(seconds: 15);

/// The push server sends a keepalive about every 45 seconds.
const _idleTimeout = Duration(minutes: 3);

const _firstDelay = Duration(seconds: 5);
const _maxDelay = Duration(minutes: 10);

/// A connection this old was a good one: the next delay is the first again.
const _stable = Duration(minutes: 2);

/// One open connection.
abstract interface class InstantSocket {
  /// Text frames are [String]s. Ends or fails with the connection.
  Stream<Object?> get frames;

  Future<void> close();
}

typedef InstantConnect = Future<InstantSocket> Function(Uri url);

class _WebSocketConnection implements InstantSocket {
  _WebSocketConnection(this._socket);

  final WebSocket _socket;

  @override
  Stream<Object?> get frames => _socket;

  @override
  Future<void> close() async {
    await _socket.close();
  }
}

/// Nothing of the app goes with it: no headers of ours, no token.
Future<InstantSocket> connectInstantSocket(Uri url) async =>
    _WebSocketConnection(
      await WebSocket.connect(
        '$url',
        // Keeps a small frame from unpacking into a large one.
        compression: CompressionOptions.compressionOff,
        customClient: HttpClient()..connectionTimeout = _connectTimeout,
      ),
    );

class InstantListener {
  /// Waits and timeouts use [Timer]; [now] measures how long a connection
  /// lived.
  InstantListener(
    this._store,
    this._poll, {
    this._connect = connectInstantSocket,
    this._now = DateTime.now,
    Random? random,
  }) : _random = random ?? Random();

  final BuiltInPushStore _store;
  final Future<void> Function() _poll;
  final InstantConnect _connect;
  final DateTime Function() _now;
  final Random _random;

  /// Returns only when there is nothing left to listen for: the subscription is
  /// gone or has another topic, or instant mode is off. Never throws.
  Future<void> run() async {
    String? topic;
    var delay = _firstDelay;
    while (true) {
      try {
        if (!await _store.readInstant()) return;
        final subscription = await _store.read();
        if (subscription == null) return;
        topic ??= subscription.topic;
        if (subscription.topic != topic) return;
        final url = _socketUrl(subscription);
        if (url == null) return;
        final (lived, over) = await _session(url, topic);
        if (over) return;
        if (lived >= _stable) delay = _firstDelay;
      } on Object {
        // Storage was not readable: waited out like a lost connection.
      }
      // Jitter only shortens, so that the longest wait stays the longest.
      final wait = delay * (1 - 0.2 * _random.nextDouble());
      await Future<void>.delayed(wait);
      delay = delay * 2 > _maxDelay ? _maxDelay : delay * 2;
    }
  }

  static Uri? _socketUrl(BuiltInSubscription subscription) {
    final origin = Uri.parse(subscription.origin);
    if (!origin.isScheme('https')) return null;
    return origin.replace(scheme: 'wss', path: '/${subscription.topic}/ws');
  }

  Future<InstantSocket?> _open(Uri url) async {
    final connecting = Future.sync(() => _connect(url));
    try {
      return await connecting.timeout(_connectTimeout);
    } on TimeoutException {
      // It may still come up, with nobody to use it.
      unawaited(connecting.then(_close).catchError((Object _) {}));
    } on Object {
      // Refused, no network, a bad certificate.
    }
    return null;
  }

  static void _close(InstantSocket socket) {
    unawaited(Future.sync(socket.close).catchError((Object _) {}));
  }

  /// One connection, from connecting until it is over. Returns how long it
  /// lived and whether listening is over for good.
  Future<(Duration, bool)> _session(Uri url, String topic) async {
    final socket = await _open(url);
    if (socket == null) return (Duration.zero, false);
    final since = _now();
    final ended = Completer<bool>();
    void end({bool over = false}) {
      if (!ended.isCompleted) ended.complete(over);
    }

    Timer? idle;
    void heard() {
      idle?.cancel();
      idle = Timer(_idleTimeout, end);
    }

    heard();
    final frames = socket.frames.listen(
      (frame) {
        final event = _eventOf(frame, topic);
        if (event == null || ended.isCompleted) return;
        heard();
        // On "open" to catch up with what came while there was no connection.
        if (event == 'open' || event == 'message') {
          unawaited(Future.sync(_poll).catchError((Object _) {}));
        }
        // A keepalive comes often enough to notice a logout.
        unawaited(
          _isWanted(topic).then((wanted) {
            if (!wanted) end(over: true);
          }),
        );
      },
      onError: (Object _) => end(),
      onDone: end,
      cancelOnError: true,
    );
    final over = await ended.future;
    idle?.cancel();
    unawaited(frames.cancel().catchError((Object _) {}));
    _close(socket);
    return (_now().difference(since), over);
  }

  Future<bool> _isWanted(String topic) async {
    try {
      return await _store.readInstant() && (await _store.read())?.topic == topic;
    } on Object {
      return true; // not readable now: asked again with the next frame
    }
  }

  /// The event of a frame of [topic]; null for everything else.
  static String? _eventOf(Object? frame, String topic) {
    if (frame is! String ||
        frame.length > maxFrameBytes ||
        utf8.encode(frame).length > maxFrameBytes) {
      return null;
    }
    try {
      if (jsonDecode(frame) case {
        'event': final String event,
        'topic': final String of,
      } when of == topic &&
          (event == 'open' || event == 'keepalive' || event == 'message')) {
        return event;
      }
    } on FormatException {
      // Not JSON.
    }
    return null;
  }
}
