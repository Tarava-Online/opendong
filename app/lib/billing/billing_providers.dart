import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../auth/auth_providers.dart';
import '../config/app_config.dart';
import 'billing_api.dart';
import 'billing_client.dart';
import 'channel_billing_client.dart';

/// The store's billing service: the Bazaar bridge in the `bazaar` flavor, a
/// stub that says "not available" everywhere else.
final billingClientProvider = Provider<BillingClient>(
  (ref) => AppConfig.useBazaarBilling
      ? ChannelBillingClient()
      : const UnavailableBillingClient(),
);

final billingApiProvider = Provider<BillingApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return BillingApi(ref.watch(dioProvider));
});

/// What the signed-in account holds. Held in memory only. Read it to gate a
/// feature (`chatActive`, `mediaActive`, `mediaValidUntil`); `enforced` false
/// means the server does not act on entitlements, so nothing is gated.
/// [Entitlements.loaded] is false until the server has answered.
final entitlementsProvider =
    NotifierProvider<EntitlementsController, Entitlements>(
      EntitlementsController.new,
    );

class EntitlementsController extends Notifier<Entitlements> {
  BillingApi get _api => ref.read(billingApiProvider);

  /// Changes with the signed-in account: answers for an earlier one are
  /// dropped.
  int _epoch = 0;
  bool _ready = false;
  Future<void>? _running;

  @override
  Entitlements build() {
    final userId = ref.watch(
      authControllerProvider.select(
        (auth) =>
            auth.status == AuthStatus.signedIn && !auth.needsEmail
            ? auth.user?.id
            : null,
      ),
    );
    _epoch++;
    _running = null;
    _ready = userId != null;
    if (_ready) Future.microtask(refresh);
    return const Entitlements();
  }

  /// Asks the server to revalidate what is due with the store (at most 6 per
  /// hour per account), then reads the answer. A failure keeps what was
  /// known; calls made while one runs share it.
  Future<void> refresh() {
    final running = _running;
    if (running != null) return running;
    if (!ref.mounted || !_ready) return Future<void>.value();
    late final Future<void> started;
    started = _load().whenComplete(() {
      if (identical(_running, started)) _running = null;
    });
    return _running = started;
  }

  Future<void> _load() async {
    final epoch = _epoch;
    try {
      final fresh = await _api.refresh();
      if (_isCurrent(epoch)) state = fresh;
    } on ApiException {
      // Rate limited or the store is unreachable: the stored state is still
      // the truth the server has.
      try {
        final fresh = await _api.entitlements();
        if (_isCurrent(epoch)) state = fresh;
      } on ApiException {
        // Keep what is known.
      }
    }
  }

  bool _isCurrent(int epoch) => ref.mounted && epoch == _epoch;

  /// Takes the answer of a purchase call.
  void apply(Entitlements entitlements) {
    if (ref.mounted) state = entitlements;
  }
}
