import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter/foundation.dart';

import 'errors.dart';
import 'interfaces.dart';
import 'models.dart';

/// What a conversation controller receives from the shared socket.
abstract class ChatConversationSink {
  ConversationRef get ref;

  /// A `change` frame. [change] is null when the rev belongs to a change
  /// private to another user (it only advances the counter) or when the item
  /// is of a type this client does not know.
  void onChangeFrame(int rev, ChatChange? change);
  void onReadFrame(int myReadSeq, int othersReadSeq);
  void onTypingFrame(String userId, int ttlSeconds);

  /// `ack` of a `sub`, or one entry of a `ping`.
  void onHead(ConversationHead head);

  /// `error` answering a `sub` (`not_found`, `limit_reached`, ...).
  void onSubscribeError(ChatErrorCode code);

  /// The socket is ready and the subscriptions were sent.
  void onConnected();
}

enum ChatConnectionState { disconnected, connecting, connected, ended }

/// One WebSocket shared by every conversation controller of a session:
/// ticket, `auth`, `sub`, reconnect with backoff, close codes (contract/
/// chat-ws.md sections 8 and 9).
class ChatSocketManager extends ChangeNotifier {
  ChatSocketManager({
    required this.transport,
    required this.factory,
    required this.auth,
    this.clock = const SystemChatClock(),
    Random? random,
    this.authTimeout = const Duration(seconds: 5),
    this.silenceTimeout = const Duration(seconds: 60),
    this.stableAfter = const Duration(seconds: 60),
  }) : _random = random ?? Random() {
    _sessionSub = auth.sessionEnded.listen((_) => _end());
  }

  final ChatTransport transport;
  final ChatSocketFactory factory;
  final ChatAuth auth;
  final ChatClock clock;
  final Duration authTimeout;
  final Duration silenceTimeout;
  final Duration stableAfter;
  final Random _random;

  static const List<int> backoffSeconds = [1, 2, 4, 8, 16, 30];
  static const int maxSubscriptions = 20;

  StreamSubscription<void>? _sessionSub;
  StreamSubscription<String>? _frameSub;
  final Map<String, ChatConversationSink> _sinks = {};
  final Map<String, ConversationRef> _pendingSubIds = {};
  ChatSocket? _socket;
  ChatConnectionState _state = ChatConnectionState.disconnected;
  bool _foreground = true;
  bool _ready = false;
  bool _disposed = false;
  bool _connecting = false;
  int _gen = 0;
  int _attempt = 0;
  int _subId = 0;
  DateTime? _connectedAt;
  Timer? _reconnectTimer;
  Timer? _authTimer;
  Timer? _watchdog;

  ChatConnectionState get state => _state;
  bool get isConnected => _state == ChatConnectionState.connected;

  /// Attempt counter, exposed for tests.
  @visibleForTesting
  int get attempt => _attempt;

  bool get _wantOpen =>
      !_disposed &&
      _state != ChatConnectionState.ended &&
      _foreground &&
      _sinks.isNotEmpty;

  void _set(ChatConnectionState s) {
    if (_state == s) return;
    _state = s;
    if (!_disposed) notifyListeners();
  }

  void attach(ConversationRef ref, ChatConversationSink sink) {
    _sinks[ref.key] = sink;
    if (_ready && _socket != null) {
      _sendSub(ref);
    } else {
      _ensure();
    }
  }

  void detach(ConversationRef ref) {
    if (_sinks.remove(ref.key) == null) return;
    if (_ready && _socket != null) {
      _send({
        't': 'unsub',
        'id': '${++_subId}',
        ..._conv(ref),
      });
    }
    if (_sinks.isEmpty) _drop(closeCode: 1000);
  }

  /// The socket is open only while the app is in the foreground.
  void setForeground(bool value) {
    if (_foreground == value) return;
    _foreground = value;
    if (value) {
      _attempt = 0;
      _ensure();
    } else {
      _drop(closeCode: 1000);
    }
  }

  /// Sends a `typing` frame; false if not connected.
  bool sendTyping(ConversationRef ref) {
    if (!_ready || _socket == null || !_sinks.containsKey(ref.key)) return false;
    _send({'t': 'typing', ..._conv(ref)});
    return true;
  }

  Map<String, Object?> _conv(ConversationRef r) =>
      {'group_id': r.tenantId, 'kind': r.kind, 'subject_id': r.subjectId};

  void _ensure() {
    if (!_wantOpen || _connecting || _socket != null) return;
    if (_reconnectTimer?.isActive ?? false) return;
    unawaited(_connect());
  }

  Future<void> _connect() async {
    _connecting = true;
    final gen = ++_gen;
    _set(ChatConnectionState.connecting);
    ChatSocket socket;
    String ticket;
    try {
      ticket = await transport.socketTicket();
      if (gen != _gen || !_wantOpen) {
        _connecting = false;
        return;
      }
      socket = await factory.open();
    } catch (e) {
      _connecting = false;
      if (gen != _gen) return;
      _scheduleReconnect(
          minDelay: e is ChatFailure ? e.retryAfter : null);
      return;
    }
    _connecting = false;
    if (gen != _gen || !_wantOpen) {
      unawaited(socket.close(1000));
      return;
    }
    _socket = socket;
    _ready = false;
    _frameSub = socket.frames.listen((f) => _onFrame(gen, f));
    unawaited(socket.closed.then((c) => _onClosed(gen, c)));
    _send({'t': 'auth', 'ticket': ticket});
    _authTimer = clock.timer(authTimeout, () {
      if (gen == _gen && !_ready) _dropAndReconnect();
    });
  }

  void _send(Map<String, Object?> frame) {
    try {
      _socket?.send(jsonEncode(frame));
    } catch (_) {
      // A closed socket reports through `closed`.
    }
  }

  void _sendSub(ConversationRef ref) {
    if (_sinks.length > maxSubscriptions) {
      final index = _sinks.keys.toList().indexOf(ref.key);
      if (index >= maxSubscriptions) {
        _sinks[ref.key]?.onSubscribeError(ChatErrorCode.limitReached);
        return;
      }
    }
    final id = '${++_subId}';
    _pendingSubIds[id] = ref;
    _send({'t': 'sub', 'id': id, ..._conv(ref)});
  }

  void _resetWatchdog(int gen) {
    _watchdog?.cancel();
    _watchdog = clock.timer(silenceTimeout, () {
      if (gen == _gen) _dropAndReconnect();
    });
  }

  ChatConversationSink? _sinkFor(Map<String, Object?> m) {
    final g = m['group_id'], k = m['kind'], s = m['subject_id'];
    if (g is! String || k is! String || s is! String) return null;
    return _sinks['$g/$k/$s'];
  }

  void _onFrame(int gen, String text) {
    if (gen != _gen) return;
    Object? decoded;
    try {
      decoded = jsonDecode(text);
    } catch (_) {
      return; // Invalid JSON from the server is ignored.
    }
    if (decoded is! Map) return;
    final m = decoded.cast<String, Object?>();
    if (_ready) _resetWatchdog(gen);
    switch (m['t']) {
      case 'ready':
        _authTimer?.cancel();
        _ready = true;
        _connectedAt = clock.now();
        _set(ChatConnectionState.connected);
        _resetWatchdog(gen);
        _pendingSubIds.clear();
        for (final sink in _sinks.values.toList()) {
          _sendSub(sink.ref);
        }
        for (final sink in _sinks.values.toList()) {
          sink.onConnected();
        }
      case 'ack':
        if (m['op'] != 'sub') return;
        _pendingSubIds.remove(m['id']);
        _sinkFor(m)?.onHead(ConversationHead.fromJson(m));
      case 'error':
        final ref = _pendingSubIds.remove(m['id']);
        if (ref != null) {
          _sinks[ref.key]?.onSubscribeError(ChatErrorCode.parse(m['code']));
        }
      case 'change':
        final sink = _sinkFor(m);
        final rev = m['rev'];
        if (sink == null || rev is! num) return;
        sink.onChangeFrame(rev.toInt(), ChatChange.fromJson(m['change']));
      case 'read':
        final sink = _sinkFor(m);
        if (sink == null) return;
        sink.onReadFrame(
            (m['my_read_seq'] as num?)?.toInt() ?? 0,
            (m['others_read_seq'] as num?)?.toInt() ?? 0);
      case 'typing':
        final sink = _sinkFor(m);
        final user = m['user_id'];
        if (sink == null || user is! String) return;
        sink.onTypingFrame(user, (m['ttl'] as num?)?.toInt() ?? 5);
      case 'ping':
        _send({'t': 'pong'});
        final list = m['conversations'];
        if (list is List) {
          for (final x in list) {
            if (x is! Map) continue;
            final entry = x.cast<String, Object?>();
            _sinkFor(entry)?.onHead(ConversationHead.fromJson(entry));
          }
        }
      default:
        break; // Unknown server frames are ignored.
    }
  }

  void _onClosed(int gen, ChatSocketClose close) {
    if (gen != _gen) return;
    final lived = _connectedAt == null
        ? Duration.zero
        : clock.now().difference(_connectedAt!);
    if (lived >= stableAfter) _attempt = 0;
    _cleanup();
    _set(ChatConnectionState.disconnected);
    switch (close.code) {
      case 4401:
        unawaited(_afterUnauthenticated(gen));
      case 4403:
        _scheduleReconnect(minDelay: Duration.zero, noIncrease: true);
      case 4409:
        _scheduleReconnect();
      case 4429:
        _scheduleReconnect(minDelay: const Duration(seconds: 30));
      default:
        // 1000, 1009, 1012, 1013, 4400 and anything unknown.
        _scheduleReconnect();
    }
  }

  Future<void> _afterUnauthenticated(int gen) async {
    var ok = false;
    try {
      ok = await auth.refresh();
    } catch (_) {}
    if (_disposed || gen != _gen) return;
    if (!ok) {
      _end();
      return;
    }
    _attempt = 0;
    _scheduleReconnect(noIncrease: true);
  }

  void _cleanup() {
    _authTimer?.cancel();
    _watchdog?.cancel();
    unawaited(_frameSub?.cancel());
    _frameSub = null;
    _socket = null;
    _ready = false;
    _connectedAt = null;
    _pendingSubIds.clear();
  }

  void _scheduleReconnect({Duration? minDelay, bool noIncrease = false}) {
    _reconnectTimer?.cancel();
    if (!_wantOpen) {
      _set(ChatConnectionState.disconnected);
      return;
    }
    final base = backoffSeconds[min(_attempt, backoffSeconds.length - 1)];
    var delay = Duration(
        milliseconds: (base * 1000 * (0.5 + _random.nextDouble() * 0.5)).round());
    if (!noIncrease) _attempt++;
    if (minDelay != null && minDelay > delay) delay = minDelay;
    if (noIncrease && minDelay == Duration.zero) delay = Duration.zero;
    _set(ChatConnectionState.disconnected);
    _reconnectTimer = clock.timer(delay, () {
      _reconnectTimer = null;
      _ensure();
    });
  }

  void _dropAndReconnect() {
    final s = _socket;
    _gen++;
    _cleanup();
    if (s != null) unawaited(s.close(1000));
    _scheduleReconnect();
  }

  void _drop({required int closeCode}) {
    final s = _socket;
    _gen++;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    _cleanup();
    if (s != null) unawaited(s.close(closeCode));
    _set(ChatConnectionState.disconnected);
  }

  void _end() {
    if (_state == ChatConnectionState.ended) return;
    _drop(closeCode: 1000);
    _set(ChatConnectionState.ended);
  }

  @override
  void dispose() {
    _disposed = true;
    _drop(closeCode: 1000);
    unawaited(_sessionSub?.cancel());
    super.dispose();
  }
}
