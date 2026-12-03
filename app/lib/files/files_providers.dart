import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/files_api.dart';
import '../auth/auth_providers.dart';

final filesApiProvider = Provider<FilesApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return FilesApi(ref.watch(dioProvider));
});
