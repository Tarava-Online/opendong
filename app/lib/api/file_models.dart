/// The shared files of an event (`files` tag of the contract, ADR-0009).
library;

import 'dart:convert';
import 'dart:typed_data';

enum FileKind { photo, music, file }

/// One shared file. [id] and the content never change.
class EventFile {
  const EventFile({
    required this.id,
    required this.kind,
    required this.name,
    required this.contentType,
    required this.byteSize,
    required this.uploadedByName,
    required this.createdAt,
    required this.preview,
    required this.canDelete,
  });

  factory EventFile.fromJson(Map<String, Object?> json) => EventFile(
    id: json['id']! as String,
    // A kind added later is shown as a plain file.
    kind: FileKind.values.asNameMap()[json['kind']] ?? FileKind.file,
    name: json['name']! as String,
    contentType: json['content_type']! as String,
    byteSize: json['byte_size']! as int,
    uploadedByName: json['uploaded_by_display_name'] as String?,
    createdAt: DateTime.parse(json['created_at']! as String),
    preview: _preview(json['preview']),
    canDelete: json['can_delete']! as bool,
  );

  final String id;
  final FileKind kind;

  /// Untrusted: sanitise before showing or writing it.
  final String name;
  final String contentType;
  final int byteSize;

  /// Null for a sender who deleted the account or left the group.
  final String? uploadedByName;
  final DateTime createdAt;

  /// Photos only: a tiny blurred JPEG.
  final Uint8List? preview;

  /// What to offer; the server decides.
  final bool canDelete;

  static Uint8List? _preview(Object? value) {
    if (value is! String || value.length > 4096) return null;
    try {
      return base64Decode(value);
    } on FormatException {
      return null;
    }
  }
}

/// One page of the list.
class EventFilePage {
  const EventFilePage({
    required this.canUpload,
    required this.usedBytes,
    required this.quotaBytes,
    required this.files,
    this.uploadBlock,
    this.giftOnly = false,
    this.nextCursor,
  });

  factory EventFilePage.fromJson(
    Map<String, Object?> json, {
    String? nextCursor,
  }) => EventFilePage(
    canUpload: json['can_upload']! as bool,
    usedBytes: json['used_bytes']! as int,
    quotaBytes: json['quota_bytes']! as int,
    files: [
      for (final item in json['files']! as List)
        EventFile.fromJson(Map<String, Object?>.from(item as Map)),
    ],
    // A value added later, or one that is not text, is not a money block.
    uploadBlock: json['upload_block'] is String
        ? json['upload_block']! as String
        : null,
    // Missing on a server without gift codes.
    giftOnly: json['gift_only'] == true,
    nextCursor: nextCursor,
  );

  final bool canUpload;

  /// Why [canUpload] is false for money: `not_paid`. Any other value is kept
  /// as the server sent it and has no effect ([uploadNeedsSubscription]).
  final String? uploadBlock;

  /// Uploading needs the media subscription. Only the value the app knows
  /// counts; an unknown one is treated as no money block.
  bool get uploadNeedsSubscription => uploadBlock == 'not_paid';

  /// Uploading works only because of the group's gift: photos only, within the
  /// limits of the gift.
  final bool giftOnly;
  final int usedBytes;
  final int quotaBytes;
  final List<EventFile> files;

  /// Null on the last page.
  final String? nextCursor;
}

/// A short-lived address of one file. Never stored.
class EventFileDownload {
  const EventFileDownload({required this.url, required this.byteSize});

  factory EventFileDownload.fromJson(Map<String, Object?> json) =>
      EventFileDownload(
        url: json['url']! as String,
        byteSize: json['byte_size']! as int,
      );

  final String url;
  final int byteSize;

  @override
  String toString() => 'EventFileDownload($byteSize bytes)';
}
