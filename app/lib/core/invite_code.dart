/// Invite codes: 10 characters of Crockford base32, shown as `ABCDE-FGHJK`.
library;

import 'payment.dart';

const int kInviteCodeLength = 10;

final RegExp _valid = RegExp(r'^[0-9A-HJKMNP-TV-Z]{10}$');

/// The canonical 10 characters of what the user typed, or null when it cannot
/// be a code. Lower case is accepted, I and L read as 1, O reads as 0.
String? normalizeInviteCode(String input) {
  // Drops spaces, dashes and the invisible marks of pasted RTL text.
  final code = normalizeAccountInput(input)
      .replaceAll(RegExp('[IL]'), '1')
      .replaceAll('O', '0');
  return _valid.hasMatch(code) ? code : null;
}

/// `ABCDEFGHJK` → `ABCDE-FGHJK`. Anything else is returned unchanged.
String formatInviteCode(String code) {
  final normalized = normalizeInviteCode(code);
  if (normalized == null) return code;
  return '${normalized.substring(0, 5)}-${normalized.substring(5)}';
}
