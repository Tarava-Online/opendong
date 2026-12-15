import 'dart:async';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../auth/auth_providers.dart';
import '../../billing/billing_providers.dart';
import '../../billing/gift_api.dart';
import '../../billing/gift_providers.dart';
import '../../groups/group_providers.dart';
import 'fal_access.dart';
import 'fal_store.dart';
import 'hafez.dart';

/// How long the gift of the group is waited for before the right is judged
/// without it; tests shorten it.
final falGiftTimeoutProvider = Provider<Duration>(
  (ref) => const Duration(seconds: 4),
);

final falStoreProvider = Provider<FalStore>(
  (ref) => FalStore(ref.watch(secureKeyValueStoreProvider)),
);

/// The source of chance for the draw; tests replace it.
final falRandomProvider = Provider<Random>((ref) => Random());

/// The bundled poems.
final falPoemsProvider = FutureProvider<List<FalPoem>>((ref) async {
  final raw = await rootBundle.loadString('assets/fal/hafez.json');
  return parseHafez(raw);
});

/// Whether the fal may be opened now. Never throws: what cannot be known is
/// read from the last known right, and when there is none the fal opens.
final falAccessProvider = FutureProvider.autoDispose<FalAccess>((ref) async {
  final entitlements = ref.watch(entitlementsProvider);
  final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
  final userId = ref.watch(authControllerProvider.select((a) => a.user?.id));
  final store = ref.watch(falStoreProvider);

  // The gift only matters when the account does not already open the fal.
  GroupGiftState? gift;
  final accountOpens =
      entitlements.loaded &&
      (!entitlements.enforced || entitlements.chatActive);
  if (!accountOpens && groupId != null) {
    try {
      gift = await ref
          .read(giftApiProvider)
          .state(groupId)
          .timeout(ref.read(falGiftTimeoutProvider));
    } on ApiException {
      gift = null;
    } on TimeoutException {
      gift = null;
    }
  }

  final judged = judgeFalAccess(entitlements: entitlements, gift: gift);
  if (userId == null || groupId == null) return resolveFalAccess(judged, null);
  if (judged != null) await store.writeAccess(userId, groupId, judged);
  final remembered = judged == null
      ? await store.readAccess(userId, groupId)
      : null;
  return resolveFalAccess(judged, remembered);
});
