/// The push payload of ADR-0008. It is hostile input: a message that does not
/// pass these checks is dropped.
library;

import 'dart:convert';
import 'dart:typed_data';

/// What the user sees as one kind of notification: at most one of each shows.
enum PushCategory { updates, messages, files }

enum PushKind {
  eventFinalized('event_finalized'),
  transferPending('transfer_pending'),
  transferConfirmed('transfer_confirmed'),
  transferRejected('transfer_rejected'),
  chatMessage('chat_message'),
  eventFiles('event_files'),
  bearerRequest('bearer_request'),
  bearerAccepted('bearer_accepted'),
  bearerEnded('bearer_ended'),
  bearerAdded('bearer_added');

  const PushKind(this.wire);

  final String wire;

  bool get isTransfer => const {
    transferPending,
    transferConfirmed,
    transferRejected,
  }.contains(this);

  PushCategory get category => switch (this) {
    chatMessage => PushCategory.messages,
    eventFiles => PushCategory.files,
    eventFinalized ||
    transferPending ||
    transferConfirmed ||
    transferRejected ||
    bearerRequest ||
    bearerAccepted ||
    bearerEnded ||
    bearerAdded => PushCategory.updates,
  };
}

/// A validated `{"v": 1, "kind": ..., "group_id": ..., "id": ...}`.
class PushNotice {
  const PushNotice._(this.kind, this.groupId, this.id);

  /// Far more than a valid payload needs; also bounds the JSON nesting.
  static const maxLength = 1024;

  static final _uuid = RegExp(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
    caseSensitive: false,
  );

  final PushKind kind;
  final String groupId;

  /// The event, the transfer, or for the bearer kinds the request or the
  /// dependent.
  final String id;

  /// Null when [bytes] is not a valid payload.
  static PushNotice? parse(Uint8List bytes) {
    if (bytes.length > maxLength) return null;
    try {
      return fromPayload(utf8.decode(bytes));
    } on FormatException {
      return null;
    }
  }

  /// Null when [payload] is not a valid payload.
  static PushNotice? fromPayload(String? payload) {
    if (payload == null || payload.length > maxLength) return null;
    final Object? json;
    try {
      json = jsonDecode(payload);
    } on FormatException {
      return null;
    }
    if (json is! Map<String, Object?>) return null;
    final version = json['v'];
    if (version is! int || version != 1) return null;
    // Read outside the closure: the type promotion of [json] does not reach into it.
    final wire = json['kind'];
    final kind = PushKind.values.where((k) => k.wire == wire);
    final groupId = json['group_id'];
    final id = json['id'];
    if (kind.isEmpty || groupId is! String || id is! String) return null;
    if (!_uuid.hasMatch(groupId) || !_uuid.hasMatch(id)) return null;
    return PushNotice._(kind.first, groupId.toLowerCase(), id.toLowerCase());
  }

  /// What the local notification carries for the tap.
  String toPayload() =>
      jsonEncode({'v': 1, 'kind': kind.wire, 'group_id': groupId, 'id': id});
}
