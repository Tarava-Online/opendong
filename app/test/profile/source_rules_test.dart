import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Static guards for the privacy rules of the app code.
void main() {
  final sources = {
    for (final file in Directory('lib').listSync(recursive: true))
      if (file is File &&
          file.path.endsWith('.dart') &&
          !file.path.startsWith('lib/l10n/gen/'))
        file.path: file.readAsStringSync(),
  };

  List<String> matching(Pattern pattern) => [
    for (final entry in sources.entries)
      if (entry.value.contains(pattern)) entry.key,
  ]..sort();

  test('nothing is printed or logged', () {
    expect(sources, isNotEmpty);
    expect(
      matching(
        RegExp(r"\bprint\(|\bdebugPrint\(|dart:developer|LogInterceptor"),
      ),
      isEmpty,
    );
  });

  test('only the session store writes to secure storage', () {
    expect(matching('package:flutter_secure_storage/'), [
      'lib/auth/session_store.dart',
    ]);
    // saved_files.dart keeps file ids and MediaStore URIs, nothing secret, and
    // outlives a logout on purpose (ADR-0009: no second download).
    expect(matching(RegExp(r'_kv\.write\(')), [
      'lib/auth/session_store.dart',
      'lib/files/saved_files.dart',
    ]);
    // file_platform.dart streams a picked file with no path into the app's
    // temporary folder, for the upload, and discards it afterwards.
    expect(matching(RegExp(r'writeAs(Bytes|String)|openWrite\(')), [
      'lib/files/file_platform.dart',
    ]);
  });

  test('network images are the avatar and receipts, in memory only', () {
    expect(matching(RegExp(r'NetworkImage|Image\.network')), [
      'lib/expenses/receipt_services.dart',
      'lib/features/profile/platform_services.dart',
    ]);
    expect(
      matching(RegExp(r'cached_network_image|flutter_cache_manager')),
      isEmpty,
    );
  });

  test('money code has no fractional numbers', () {
    // Everything that holds or computes amounts; screens use doubles for
    // layout only.
    final money = [
      for (final path in sources.keys)
        if (path.startsWith('lib/expenses/') ||
            path.startsWith('lib/api/expense') ||
            path == 'lib/features/expenses/expense_format.dart')
          path,
    ];
    expect(money, contains('lib/expenses/money.dart'));
    final fraction = RegExp(r'\bdouble\b|\bnum\b|toDouble|\.toInt\(');
    for (final path in money) {
      expect(fraction.hasMatch(sources[path]!), isFalse, reason: path);
    }
  });
}
