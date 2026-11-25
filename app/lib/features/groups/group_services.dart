/// The device features the group screens need, behind providers so that tests
/// can replace them.
library;

import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:share_plus/share_plus.dart';

typedef SendText = Future<void> Function(String text);

/// Opens the Android share sheet with plain text.
final shareTextProvider = Provider<SendText>((ref) {
  return (text) async {
    await SharePlus.instance.share(ShareParams(text: text));
  };
});

final copyTextProvider = Provider<SendText>((ref) {
  return (text) => Clipboard.setData(ClipboardData(text: text));
});
