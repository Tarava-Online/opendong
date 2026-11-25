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
    expect(matching(RegExp(r'_kv\.write\(')), ['lib/auth/session_store.dart']);
    expect(matching(RegExp(r'writeAs(Bytes|String)|openWrite\(')), isEmpty);
  });

  test('the avatar is the only network image', () {
    expect(matching(RegExp(r'NetworkImage|Image\.network')), [
      'lib/features/profile/platform_services.dart',
    ]);
  });
}
