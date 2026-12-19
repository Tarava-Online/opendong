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

  test('only the session store and the push receiver write to secure storage', () {
    expect(matching('package:flutter_secure_storage/'), [
      'lib/storage/secure_key_value_store.dart',
    ]);
    // The push receiver keeps its own keys, never a session token (ADR-0013).
    // saved_files.dart keeps file ids and MediaStore URIs, nothing secret, and
    // outlives a logout on purpose (ADR-0009: no second download).
    // fal_store.dart keeps the numbers of the poems already shown and the last
    // known right to open the fal, no name and no text of the user.
    // gallery_seen_store.dart keeps ids and times for the "new" badges until
    // the session ends.
    expect(matching(RegExp(r'_kv\.write\(')), [
      'lib/auth/session_store.dart',
      'lib/features/fal/fal_store.dart',
      'lib/files/gallery_seen_store.dart',
      'lib/files/saved_files.dart',
      'lib/push/builtin_store.dart',
    ]);
    // file_platform.dart streams a picked file with no path into the app's
    // temporary folder, for the upload, and discards it afterwards.
    // remote_skin_providers.dart keeps the season the server offers to
    // everyone: colours, a greeting and pictures, nothing of the user.
    // picture_cache.dart keeps loaded pictures in the app's private cache
    // until the session ends (DONG-127).
    // group_services.dart writes the fal picture (a poem, nothing of the
    // user) to the temporary folder for the share sheet.
    expect(matching(RegExp(r'writeAs(Bytes|String)|openWrite\(')), [
      'lib/features/groups/group_services.dart',
      'lib/files/file_platform.dart',
      'lib/files/picture_cache.dart',
      'lib/theme/remote_skin_providers.dart',
    ]);
  });

  test('pictures come from the network in one place, which clears them at logout', () {
    expect(matching(RegExp(r'NetworkImage|Image\.network')), [
      'lib/files/picture_cache.dart',
    ]);
    final endSession = sources['lib/auth/auth_providers.dart']!;
    // At the end of a session and at a start without one (a killed logout).
    expect('pictureCacheProvider).clear()'.allMatches(endSession), hasLength(2));
    expect('photoStoreProvider).clear()'.allMatches(endSession), hasLength(2));
    expect(
      matching(RegExp(r'cached_network_image|flutter_cache_manager')),
      isEmpty,
    );
  });

  test('billing: no payment links, no storage, no prices in the code', () {
    final billing = [
      for (final path in sources.keys)
        if (path.startsWith('lib/billing/') ||
            path.startsWith('lib/features/billing/'))
          path,
    ];
    expect(billing, contains('lib/billing/purchase_controller.dart'));
    for (final path in billing) {
      final text = sources[path]!;
      // Bazaar rule: no link to another way of paying.
      expect(text, isNot(contains('url_launcher')), reason: path);
      expect(text, isNot(contains('http')), reason: path);
      // Purchase tokens are never stored on the phone.
      expect(text, isNot(contains('SecureKeyValueStore')), reason: path);
      expect(text, isNot(contains('dart:io')), reason: path);
      expect(text, isNot(contains('shared_preferences')), reason: path);
    }
    // The store's library is Kotlin only; Dart reaches it by channel.
    expect(matching('poolakey'), isEmpty);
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
