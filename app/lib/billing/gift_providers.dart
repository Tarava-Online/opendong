import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../auth/auth_providers.dart';
import '../config/app_config.dart';
import 'gift_api.dart';

final giftApiProvider = Provider<GiftApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return GiftApi(ref.watch(dioProvider));
});

/// Whether this build has the gift code field (not the Cafe Bazaar build).
final giftCodesOfferedProvider = Provider<bool>(
  (ref) => AppConfig.giftCodesOffered,
);

/// The gift of a group. A server without gift codes, and any failure, reads
/// as "no gift": nothing is offered and no error is shown. Invalidate it after
/// something that changes the gift.
final groupGiftProvider = FutureProvider.autoDispose
    .family<GroupGiftState, String>((ref, groupId) async {
      ref.watch(authControllerProvider.select((auth) => auth.user?.id));
      try {
        return await ref.read(giftApiProvider).state(groupId);
      } on ApiException {
        return const GroupGiftState();
      }
    });

/// Whether to offer the gift code field for a group.
final giftEntryProvider = Provider.autoDispose.family<bool, String>(
  (ref, groupId) =>
      ref.watch(giftCodesOfferedProvider) &&
      (ref.watch(groupGiftProvider(groupId)).value?.canRedeem ?? false),
);
