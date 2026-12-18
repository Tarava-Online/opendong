/// What the built-in receiver keeps (ADR-0013): where to poll and the keys, in
/// secure storage. Used by the background job, so nothing here may import the
/// API client or the session.
library;

import 'dart:convert';

import '../storage/secure_key_value_store.dart';

/// `https://host` or `https://host:port`, lowercase, nothing else: the shape the
/// server accepts for an allowed origin (ADR-0008).
final _origin = RegExp(
  r'^https://[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
  r'(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*(:[1-9][0-9]{0,4})?$',
);
final _topic = RegExp(r'^up[A-Za-z0-9]{12}$');

bool isPushOrigin(String value) =>
    value.length <= 255 &&
    _origin.hasMatch(value) &&
    (Uri.tryParse(value)?.port ?? 0) <= 65535;

/// One registration of the built-in receiver.
class BuiltInSubscription {
  const BuiltInSubscription({
    required this.origin,
    required this.topic,
    required this.keys,
  });

  /// The operator's push server, from `app_server`.
  final String origin;

  /// Random; whoever knows it can read and write the topic.
  final String topic;

  /// The Web Push key pair and auth secret, as `webpush_encryption` writes them.
  final String keys;

  /// What the server posts to.
  String get endpoint => '$origin/$topic?up=1';
}

/// How far the topic was read.
class PushCursor {
  const PushCursor({this.since, this.seen = const []});

  /// The time of the newest message read, in the push server's seconds.
  final int? since;

  /// Ids of the latest messages read: `since` returns them again.
  final List<String> seen;
}

class BuiltInPushStore {
  const BuiltInPushStore(this._kv);

  static const subscriptionKey = 'push_builtin_subscription';
  static const cursorKey = 'push_builtin_cursor';
  static const instantKey = 'push_builtin_instant';

  final SecureKeyValueStore _kv;

  /// Whether the user wants a connection kept open for the subscription.
  Future<bool> readInstant() async => await _kv.read(instantKey) == 'true';

  Future<void> writeInstant(bool on) =>
      on ? _kv.write(instantKey, 'true') : _kv.delete(instantKey);

  /// Null when there is none, or what is stored is not usable.
  Future<BuiltInSubscription?> read() async {
    final json = await _readJson(subscriptionKey);
    if (json case {
      'origin': final String origin,
      'topic': final String topic,
      'keys': final String keys,
    } when isPushOrigin(origin) && _topic.hasMatch(topic)) {
      return BuiltInSubscription(origin: origin, topic: topic, keys: keys);
    }
    return null;
  }

  Future<void> write(BuiltInSubscription subscription) => _kv.write(
    subscriptionKey,
    jsonEncode({
      'origin': subscription.origin,
      'topic': subscription.topic,
      'keys': subscription.keys,
    }),
  );

  /// The cursor of [topic]; an empty one when the stored one is of another.
  Future<PushCursor> readCursor(String topic) async {
    final json = await _readJson(cursorKey);
    if (json case {
      'topic': final String stored,
      'since': final int? since,
      'seen': final List<Object?> seen,
    } when stored == topic) {
      return PushCursor(since: since, seen: [...seen.whereType<String>()]);
    }
    return const PushCursor();
  }

  Future<void> writeCursor(String topic, PushCursor cursor) => _kv.write(
    cursorKey,
    jsonEncode({'topic': topic, 'since': cursor.since, 'seen': cursor.seen}),
  );

  /// Forgets everything, the keys first.
  Future<void> wipe() async {
    try {
      await _kv.delete(subscriptionKey);
    } finally {
      try {
        await _kv.delete(cursorKey);
      } finally {
        await _kv.delete(instantKey);
      }
    }
  }

  Future<Object?> _readJson(String key) async {
    final raw = await _kv.read(key);
    if (raw == null) return null;
    try {
      return jsonDecode(raw);
    } on FormatException {
      return null;
    }
  }
}
