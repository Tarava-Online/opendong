import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show ProviderOrFamily;
import 'package:uuid/uuid.dart';

import '../api/event_models.dart';
import '../api/group_models.dart';
import '../api/ledger_api.dart';
import '../api/ledger_models.dart';
import '../auth/auth_providers.dart';
import '../events/event_providers.dart';
import '../groups/group_providers.dart';

final ledgerApiProvider = Provider<LedgerApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return LedgerApi(ref.watch(dioProvider));
});

/// How many rows the first page of a list asks for. Screens load more with
/// the page's cursor.
const int ledgerPageSize = 30;

/// Fetches something of the current group. Null while the user has no group.
///
/// Another account or another group starts a new fetch: what an earlier one
/// got is never shown to this one. Every provider below is `autoDispose`, so
/// nothing is kept once no screen shows it.
Future<T?> _forCurrentGroup<T>(
  Ref ref,
  Future<T> Function(LedgerApi api, String groupId) fetch,
) async {
  ref.watch(authControllerProvider.select((auth) => auth.user?.id));
  final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
  if (groupId == null) return null;
  return fetch(ref.watch(ledgerApiProvider), groupId);
}

/// The caller's own balance and deposit.
final myBalanceProvider = FutureProvider.autoDispose<MyBalance?>(
  (ref) => _forCurrentGroup(ref, (api, g) => api.myBalance(g)),
);

/// The suggested transfers that concern the caller.
final settlementProvider = FutureProvider.autoDispose<MySettlement?>(
  (ref) => _forCurrentGroup(ref, (api, g) => api.settlement(g)),
);

/// The fund as the caller may see it.
final fundProvider = FutureProvider.autoDispose<Fund?>(
  (ref) => _forCurrentGroup(ref, (api, g) => api.fund(g)),
);

/// The most the API returns in one page; the lists that must be complete ask
/// for this many.
const int ledgerMaxPage = 100;

/// The transfers that wait for an answer, newest first. Asked for by status
/// (not cut out of the newest rows of any status): an old one that still
/// needs the caller must not drop out of view.
final pendingTransfersProvider = FutureProvider.autoDispose<TransferPage?>(
  (ref) => _forCurrentGroup(
    ref,
    (api, g) => api.transfers(
      g,
      status: LedgerStatus.pending,
      limit: ledgerMaxPage,
    ),
  ),
);

/// The personal debts that wait for an answer, newest first.
final pendingDebtsProvider = FutureProvider.autoDispose<DebtPage?>(
  (ref) => _forCurrentGroup(
    ref,
    (api, g) =>
        api.debts(g, status: LedgerStatus.pending, limit: ledgerMaxPage),
  ),
);

/// The first page of the caller's personal debts, newest first.
final debtsProvider = FutureProvider.autoDispose<DebtPage?>(
  (ref) =>
      _forCurrentGroup(ref, (api, g) => api.debts(g, limit: ledgerPageSize)),
);

/// The first page of the caller's own journal lines, newest first.
final myEntriesProvider = FutureProvider.autoDispose<LedgerLinePage?>(
  (ref) => _forCurrentGroup(
    ref,
    (api, g) => api.myEntries(g, limit: ledgerPageSize),
  ),
);

/// The dong table of one event of the current group.
final eventDongProvider = FutureProvider.autoDispose.family<EventDong?, String>(
  (ref, eventId) =>
      _forCurrentGroup(ref, (api, g) => api.eventDong(g, eventId)),
);

/// Events that are under way or over but not finalized yet. Their shares are
/// in no balance until the organizer finalizes them (ADR-0007), so the
/// settlement tab points at them.
final unfinalizedEventsProvider =
    FutureProvider.autoDispose<List<EventSummary>>((ref) async {
      ref.watch(authControllerProvider.select((auth) => auth.user?.id));
      final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
      if (groupId == null) return const [];
      final page = await ref.watch(eventsApiProvider).events(
        groupId,
        phases: const [EventPhase.active, EventPhase.past],
        limit: 10,
      );
      return page.events;
    });

/// What a money action (a payment, a deposit, a confirmation, a reopen)
/// changes. Invalidate each with `ref.invalidate`.
final List<ProviderOrFamily> ledgerProviders = [
  myBalanceProvider,
  settlementProvider,
  fundProvider,
  pendingTransfersProvider,
  debtsProvider,
  pendingDebtsProvider,
  myEntriesProvider,
  eventDongProvider,
  unfinalizedEventsProvider,
];

/// Makes the id of a new transfer or debt: once per form, reused on a retry
/// after a lost answer so the server sees the same create again.
final newLedgerIdProvider = Provider<String Function()>(
  (ref) => const Uuid().v4,
);

/// The people of the current group (names for the ids in ledger answers).
final groupPeopleProvider = FutureProvider.autoDispose<List<Person>?>((ref) async {
  ref.watch(authControllerProvider.select((auth) => auth.user?.id));
  final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
  if (groupId == null) return null;
  return ref.watch(groupsApiProvider).people(groupId);
});

/// Reloads everything a money action changes: pass `ref.invalidate`.
void refreshLedger(void Function(ProviderOrFamily provider) invalidate) {
  for (final provider in ledgerProviders) {
    invalidate(provider);
  }
}
