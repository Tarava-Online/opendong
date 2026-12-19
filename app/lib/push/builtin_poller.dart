/// Reads the topic of the built-in receiver once (ADR-0013). Runs also without
/// the app, so nothing here may import the API client or the session: no token
/// is ever sent.
///
/// Everything the push server answers is hostile input: whatever does not pass
/// is dropped without a word.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:webpush_encryption/webpush_encryption.dart';

import 'builtin_store.dart';
import 'push_message.dart';
import 'push_platform.dart';

/// The most of one answer that is read.
const maxPollBytes = 256 * 1024;

/// A Web Push message is at most one record of 4096 bytes.
const _maxMessageBytes = 4096;

/// How many message ids are remembered.
const _maxSeen = 200;

const _connectTimeout = Duration(seconds: 10);
const _pollTimeout = Duration(seconds: 20);

/// Gets the text at [url].
typedef PushFetch = Future<String> Function(Uri url);

bool _httpsOnly(Uri url) => url.isScheme('https') && url.userInfo.isEmpty;

/// A plain GET with nothing of the app in it: no headers of ours, no cookies,
/// no redirects, a time limit and a size limit. Throws on any other answer than
/// 200. Past [maxPollBytes] only the complete lines read so far are returned, so
/// that a full topic is still worked through.
///
/// [accepts] is replaced in tests only, which have no certificate.
Future<String> fetchPushMessages(
  Uri url, {
  bool Function(Uri url) accepts = _httpsOnly,
  Duration timeout = _pollTimeout,
}) async {
  if (!accepts(url)) throw ArgumentError('not an https address');
  final client = HttpClient()..connectionTimeout = _connectTimeout;
  try {
    return await _get(client, url).timeout(timeout);
  } finally {
    client.close(force: true);
  }
}

Future<String> _get(HttpClient client, Uri url) async {
  final request = await client.getUrl(url);
  request.followRedirects = false;
  final response = await request.close();
  if (response.statusCode != HttpStatus.ok) {
    throw HttpException('status ${response.statusCode}');
  }
  final bytes = BytesBuilder(copy: false);
  var cut = false;
  await for (final chunk in response) {
    final room = maxPollBytes - bytes.length;
    if (chunk.length > room) {
      bytes.add(chunk.sublist(0, room));
      cut = true;
      break;
    }
    bytes.add(chunk);
  }
  var data = bytes.takeBytes();
  if (cut) data = data.sublist(0, data.lastIndexOf(0x0a) + 1);
  return utf8.decode(data, allowMalformed: true);
}

class BuiltInPoller {
  BuiltInPoller(
    this._store,
    this._notifications, {
    this._fetch = fetchPushMessages,
  });

  final BuiltInPushStore _store;
  final PushNotifications _notifications;
  final PushFetch _fetch;
  Future<void>? _running;
  bool _again = false;

  /// Shows the generic notification for the newest valid new message of each
  /// category. A call during a run makes one more run follow it: that run may
  /// have read the topic before the message was there. Never throws: delivery
  /// is best effort.
  Future<void> poll() {
    _again = true;
    return _running ??= _run();
  }

  Future<void> _run() async {
    try {
      while (_again) {
        _again = false;
        try {
          await _poll();
        } on Object {
          // The next poll tries again.
        }
      }
    } finally {
      // In the same step as the last look at [_again]: no call falls between.
      _running = null;
    }
  }

  Future<void> _poll() async {
    final subscription = await _store.read();
    if (subscription == null) return;
    final topic = subscription.topic;
    final cursor = await _store.readCursor(topic);
    final url = Uri.parse(
      '${subscription.origin}/$topic/json',
    ).replace(queryParameters: {'poll': '1', 'since': '${cursor.since ?? 'all'}'});
    final answer = await _fetch(url);
    final keys = await WebPushKeySet.deserialize(subscription.keys);

    var since = cursor.since;
    final seen = [...cursor.seen];
    final newest = <PushCategory, PushNotice>{};
    for (final line in const LineSplitter().convert(answer)) {
      final message = _Message.parse(line, topic);
      if (message == null || seen.contains(message.id)) continue;
      seen.add(message.id);
      if (since == null || message.time > since) since = message.time;
      final notice = await _open(keys, message.body);
      if (notice != null) newest[notice.kind.category] = notice;
    }
    if (seen.length > _maxSeen) seen.removeRange(0, seen.length - _maxSeen);

    // Switched off or logged out while this ran: leave nothing, show nothing.
    if (!await _isCurrent(topic)) return;
    await _store.writeCursor(topic, PushCursor(since: since, seen: seen));
    if (!await _isCurrent(topic)) {
      await _store.wipe();
      return;
    }
    for (final notice in newest.values) {
      try {
        await _notifications.show(notice);
      } on Object {
        // One that cannot be shown does not stop the others.
      }
    }
  }

  Future<bool> _isCurrent(String topic) async =>
      (await _store.read())?.topic == topic;

  /// Null when [body] cannot be decrypted with our keys or is not a notice.
  Future<PushNotice?> _open(WebPushKeySet keys, Uint8List body) async {
    try {
      return PushNotice.parse(await WebPush().decrypt(keys, body));
    } on Object {
      return null;
    }
  }
}

/// One line of the ntfy JSON stream that carries a message for [topic].
class _Message {
  const _Message(this.id, this.time, this.body);

  final String id;
  final int time;
  final Uint8List body;

  static _Message? parse(String line, String topic) {
    try {
      final json = jsonDecode(line);
      if (json case {
        'event': 'message',
        'topic': final String of,
        'id': final String id,
        'time': final int time,
        'message': final String text,
      } when of == topic && id.isNotEmpty && id.length <= 64 && time > 0) {
        // ntfy keeps a binary body as base64 and says so.
        final body = json['encoding'] == 'base64'
            ? base64.decode(text)
            : utf8.encode(text);
        if (body.length > _maxMessageBytes) return null;
        return _Message(id, time, body);
      }
    } on FormatException {
      // Not JSON, or not base64.
    }
    return null;
  }
}
