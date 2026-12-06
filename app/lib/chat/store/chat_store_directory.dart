import 'dart:io';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';

/// Where the encrypted chat databases live: the app-private support directory
/// (not backed up: see `data_extraction_rules.xml` and `allowBackup=false`).
///
/// Its own file, so that the auth layer can reach it (to clear what a session
/// left behind) without importing the chat providers.
final chatStoreDirectoryProvider = Provider<Future<Directory> Function()>(
  (ref) => () async {
    final base = await getApplicationSupportDirectory();
    return Directory('${base.path}${Platform.pathSeparator}chat');
  },
);
