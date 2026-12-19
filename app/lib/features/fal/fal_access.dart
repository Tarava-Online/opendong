/// The right to open the fal: the same rule as the chat, judged with what the
/// app already knows.
library;

import '../../billing/billing_api.dart';
import '../../billing/gift_api.dart';

enum FalAccess { open, locked }

/// The right from the account's entitlements and the group's gift, or null
/// when neither says enough (the server has not answered, for instance
/// because the phone is offline).
///
/// Open when the server does not enforce entitlements, when the account has
/// the chat, or when the group has a running gift. Locked only when the
/// entitlements are known and the gift is known not to run.
/// [gift] is null when it could not be read.
FalAccess? judgeFalAccess({
  required Entitlements entitlements,
  required GroupGiftState? gift,
}) {
  final open =
      entitlements.loaded &&
      (!entitlements.enforced || entitlements.chatActive);
  if (open) return FalAccess.open;
  if (gift?.running != null) return FalAccess.open;
  if (entitlements.loaded && gift != null) return FalAccess.locked;
  return null;
}

/// What to do with the judgement: the last known right when there is none now,
/// and open when there never was one.
FalAccess resolveFalAccess(FalAccess? judged, FalAccess? remembered) =>
    judged ?? remembered ?? FalAccess.open;

/// Whether two columns fit: [width] is what the poem has, [textScale] the
/// user's text scale. A phone held upright reads the hemistichs one under the
/// other; side by side only on a landscape or tablet page. At a large scale a
/// hemistich needs the whole line.
bool falTwoColumns(double width, double textScale) =>
    width >= 520 && textScale <= 1.15;
