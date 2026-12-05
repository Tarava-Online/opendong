import 'dart:convert';
import 'dart:io';

import 'package:chat_kit/chat_kit.dart';
import 'package:dongino/chat/chat_strings.dart';
import 'package:dongino/chat/chat_theme.dart';
import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:dongino/theme/app_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, Object?> _arb(String name) =>
    jsonDecode(File('lib/l10n/$name.arb').readAsStringSync())
        as Map<String, Object?>;

Set<String> _chatKeys(Map<String, Object?> arb) => {
  for (final k in arb.keys)
    if (k.startsWith('chat') && k != 'chatTile') k,
};

void main() {
  final fa = _arb('app_fa');
  final en = _arb('app_en');

  test('every chat key exists in both languages, with the same placeholders',
      () {
    expect(_chatKeys(fa), isNotEmpty);
    expect(_chatKeys(fa), _chatKeys(en));
    for (final k in _chatKeys(fa)) {
      expect(fa[k], isA<String>(), reason: k);
      expect((fa[k]! as String).trim(), isNotEmpty, reason: k);
      expect((en[k]! as String).trim(), isNotEmpty, reason: k);
      final holes = RegExp(r'\{(\w+)\}');
      Set<String> names(Object? v) =>
          {for (final m in holes.allMatches(v! as String)) m.group(1)!};
      expect(names(fa[k]), names(en[k]), reason: 'placeholders of $k');
    }
  });

  test('the Persian text is Persian (no left over English)', () {
    final persian = RegExp(r'[؀-ۿ]');
    for (final k in _chatKeys(fa)) {
      final v = fa[k]! as String;
      if (v == '{count}') continue;
      expect(persian.hasMatch(v), isTrue, reason: k);
      final withoutHoles = v.replaceAll(RegExp(r'\{\w+\}'), '');
      expect(RegExp(r'[A-Za-z]{3,}').hasMatch(withoutHoles), isFalse,
          reason: k);
    }
  });

  for (final locale in ['fa', 'en']) {
    test('$locale: every string of the kit is supplied and non empty', () {
      final l10n = lookupAppLocalizations(Locale(locale));
      final s = AppChatStrings(l10n);
      final all = <String>[
        s.messageDeleted, s.messageHidden, s.deletedAccount, s.edited,
        s.sending, s.sendFailed, s.retry, s.discard, s.composerHint, s.send,
        s.cancel, s.replyingTo, s.editingMessage, s.readOnlyDraft,
        s.readOnlyCancelled, s.readOnlyGeneric, s.empty, s.loading,
        s.loadError, s.offline, s.connecting, s.unreadDivider,
        s.scrollToBottom, s.pinnedMessage, s.actionReply, s.actionReact,
        s.actionEdit, s.actionDeleteEveryone, s.actionDeleteForMe,
        s.actionPin, s.actionUnpin, s.actionCopy, s.confirmDeleteEveryone,
        s.confirmDeleteForMe, s.mentionNoResults, s.today, s.yesterday,
        s.typing(['a']), s.typing(['a', 'b']), s.typing(['a', 'b', 'c']),
        s.charactersLeft(12), s.dateLabel(DateTime(2026, 12, 5)),
        s.timeLabel(DateTime(2026, 12, 5, 9, 7)),
      ];
      for (final text in all) {
        expect(text.trim(), isNotEmpty);
      }
      expect(s.typing(const []), isEmpty);
      // One distinct, non empty error text per known code.
      for (final code in ChatErrorCode.values) {
        expect(s.errorText(code).trim(), isNotEmpty, reason: code.wire);
      }
      expect(s.errorText(ChatErrorCode.chatReadOnly),
          isNot(s.errorText(ChatErrorCode.rateLimited)));
    });
  }

  test('Persian dates are Jalali with Persian digits', () {
    final s = AppChatStrings(lookupAppLocalizations(const Locale('fa')));
    // 2026-12-05 is 14 Azar 1405.
    expect(s.dateLabel(DateTime(2026, 12, 5)), '۱۴ آذر ۱۴۰۵');
    expect(s.timeLabel(DateTime(2026, 12, 5, 9, 7).toUtc()).length, 5);
    expect(s.charactersLeft(12), '۱۲');
  });

  test('typing names are in the text', () {
    final s = AppChatStrings(lookupAppLocalizations(const Locale('fa')));
    expect(s.typing(['سارا']), 'سارا در حال نوشتن است');
    expect(s.typing(['سارا', 'رضا']), contains('رضا'));
  });

  test('the chat theme follows the light and the dark scheme', () {
    final light = buildChatTheme(AppTheme.light);
    final dark = buildChatTheme(AppTheme.dark);
    expect(light.ownBubble, AppTheme.light.colorScheme.primary);
    expect(dark.ownBubble, AppTheme.dark.colorScheme.primary);
    expect(light.ownBubble, isNot(dark.ownBubble));
    expect(light.otherBubble, isNot(dark.otherBubble));
    expect(light.bubbleRadius, 20);
    expect(light.bodyStyle.fontFamily, 'Vazirmatn');
  });
}
