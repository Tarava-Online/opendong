/// The device features the group screens need, behind providers so that tests
/// can replace them.
library;

import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:url_launcher/url_launcher.dart';

typedef SendText = Future<void> Function(String text);

/// Opens the Android share sheet with plain text.
final shareTextProvider = Provider<SendText>((ref) {
  return (text) async {
    await SharePlus.instance.share(ShareParams(text: text));
  };
});

/// Shares a PNG picture together with [text] (the plain-text form of it).
typedef SendImage = Future<void> Function(Uint8List png, String text);

/// Opens the Android share sheet with a PNG picture. The picture goes through
/// a file in the temp directory; when that cannot be written the bytes are
/// handed over directly.
final shareImageProvider = Provider<SendImage>(
  (ref) => (png, text) => _sharePng(png, text, 'fal.png'),
);

/// The same, for the results card of a game: the file is `results.png`.
final shareResultsImageProvider = Provider<SendImage>(
  (ref) => (png, text) => _sharePng(png, text, 'results.png'),
);

Future<void> _sharePng(Uint8List png, String text, String name) async {
  XFile file;
  try {
    final dir = await getTemporaryDirectory();
    final path = '${dir.path}/$name';
    await File(path).writeAsBytes(png, flush: true);
    file = XFile(path, mimeType: 'image/png', name: name);
  } on Exception {
    file = XFile.fromData(png, mimeType: 'image/png', name: name);
  }
  await SharePlus.instance.share(ShareParams(text: text, files: [file]));
}

/// Opens a web address in the browser; false when nothing took it.
typedef OpenLink = Future<bool> Function(Uri uri);

final openLinkProvider = Provider<OpenLink>((ref) {
  return (uri) async {
    try {
      return await launchUrl(uri, mode: LaunchMode.externalApplication);
    } on PlatformException {
      return false;
    }
  };
});

final copyTextProvider = Provider<SendText>((ref) {
  return (text) => Clipboard.setData(ClipboardData(text: text));
});
