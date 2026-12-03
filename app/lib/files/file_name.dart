/// Rules for names and sizes of shared files (ADR-0009).
library;

import 'dart:convert';

/// The accepted stored types and the extension of each.
const Map<String, String> kSharedFileExtensions = {
  'image/jpeg': 'jpg',
  'audio/mpeg': 'mp3',
  'audio/mp4': 'm4a',
  'audio/ogg': 'ogg',
  'application/pdf': 'pdf',
  'text/plain; charset=utf-8': 'txt',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document':
      'docx',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation':
      'pptx',
};

/// Control, format, surrogate, private-use and unassigned characters.
final RegExp _invisible = RegExp(
  r'[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}]',
  unicode: true,
);
final RegExp _reserved = RegExp(r'[<>:"|?*]');
final RegExp _space = RegExp(r'\s+');
final RegExp _leading = RegExp(r'^[. ]+');
final RegExp _trailing = RegExp(r'[. ]+$');

/// A name from the server, made safe to show and to write to the phone: the
/// server's own rules applied again, with the extension of [contentType]. An
/// unknown type gets no extension. (Unicode NFC is applied where the file is
/// written.)
String safeFileName(String name, String contentType) {
  final cut = name.lastIndexOf(RegExp(r'[/\\]'));
  var stem = name
      .substring(cut + 1)
      .replaceAllMapped(_invisible, (m) {
        final c = m[0]!;
        // ZWNJ and ZWJ are part of Persian and emoji text.
        return c == '‌' || c == '‍' ? c : '';
      })
      .replaceAll(_reserved, '')
      .replaceAll(_space, ' ')
      .replaceFirst(_leading, '')
      .replaceFirst(_trailing, '');
  final dot = stem.lastIndexOf('.');
  if (dot > 0) stem = stem.substring(0, dot);

  final kept = StringBuffer();
  var characters = 0;
  var bytes = 0;
  for (final rune in stem.runes) {
    final character = String.fromCharCode(rune);
    bytes += utf8.encode(character).length;
    if (++characters > 100 || bytes > 180) break;
    kept.write(character);
  }
  stem = kept.toString().replaceFirst(_trailing, '');
  if (stem.isEmpty) stem = 'file';
  final extension = kSharedFileExtensions[contentType];
  return extension == null ? stem : '$stem.$extension';
}
