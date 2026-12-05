import 'dart:async';

import 'package:chat_kit/chat_kit.dart';

import '../api/api_error.dart';

/// [ChatAuth] of one signed-in session.
///
/// Tokens are refreshed by the app's auth interceptor, not here: [refresh]
/// makes one authenticated call, which refreshes the tokens on a 401 and
/// expires the session (through the existing path) when the refresh token is
/// rejected. [end] is called by the session provider when the session goes
/// away for any reason (logout, expiry or revocation, account deletion, another
/// account).
class AppChatAuth implements ChatAuth {
  AppChatAuth({required this.userId, required this._probe});

  @override
  final String userId;

  final Future<void> Function() _probe;
  // Synchronous: the socket manager and the controllers must hear it before
  // the session provider disposes them in the same step.
  final StreamController<void> _ended = StreamController<void>.broadcast(
    sync: true,
  );
  bool _isEnded = false;

  @override
  Stream<void> get sessionEnded => _ended.stream;

  @override
  Future<bool> refresh() async {
    if (_isEnded) return false;
    try {
      await _probe();
      return !_isEnded;
    } on ApiException catch (e) {
      // Offline or 503 is not the end of the session: let the socket manager
      // back off and try again.
      return e.code == ApiErrorCode.network ||
              e.code == ApiErrorCode.unavailable
          ? !_isEnded
          : false;
    }
  }

  /// Tells every listener the session is over. Idempotent.
  void end() {
    if (_isEnded) return;
    _isEnded = true;
    _ended.add(null);
    unawaited(_ended.close());
  }
}
