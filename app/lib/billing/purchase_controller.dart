import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../auth/auth_providers.dart';
import 'billing_api.dart';
import 'billing_client.dart';
import 'billing_providers.dart';

enum CatalogStatus {
  loading,
  ready,

  /// This build or phone cannot buy (no Bazaar, or a build without it), or
  /// the server sells nothing.
  unavailable,

  /// The store or the server could not be reached; trying again can help.
  failed,
}

enum PurchasePhase {
  idle,

  /// Talking to the store or the server.
  working,

  /// The entitlement is active.
  done,

  /// The user closed the store's screen. Not an error.
  cancelled,

  /// The store has the purchase and the server has not confirmed it yet
  /// (server 503, rate limit, no network). It is kept and tried again; the
  /// user is never told that it failed.
  pending,

  /// The purchase belongs to another account of this server (409).
  conflict,

  /// The server refuses the purchase (refunded, not a purchase of this
  /// product, unknown to the store).
  rejected,

  /// Nothing was bought: the failure came before the store charged
  /// anything (no intent, store error).
  failed,
}

/// The state of the purchase screen. It never holds a purchase token or a
/// payload.
class PurchaseState {
  const PurchaseState({
    this.catalog = CatalogStatus.loading,
    this.details = const {},
    this.phase = PurchasePhase.idle,
    this.sku,
    this.error,
    this.storeHasMedia = false,
  });

  final CatalogStatus catalog;

  /// Store details by SKU: the only source of prices.
  final Map<String, SkuDetail> details;
  final PurchasePhase phase;

  /// The product of the running or last purchase.
  final String? sku;

  /// Why [PurchasePhase.failed] happened.
  final ApiErrorCode? error;

  /// The store reports a media subscription of this user: no other media
  /// plan may be bought while it lasts.
  final bool storeHasMedia;

  bool get busy => phase == PurchasePhase.working;

  PurchaseState copyWith({
    CatalogStatus? catalog,
    Map<String, SkuDetail>? details,
    PurchasePhase? phase,
    String? sku,
    ApiErrorCode? error,
    bool? storeHasMedia,
  }) => PurchaseState(
    catalog: catalog ?? this.catalog,
    details: details ?? this.details,
    phase: phase ?? this.phase,
    sku: sku ?? this.sku,
    error: phase == null ? (error ?? this.error) : error,
    storeHasMedia: storeHasMedia ?? this.storeHasMedia,
  );
}

final purchaseControllerProvider =
    NotifierProvider.autoDispose<PurchaseController, PurchaseState>(
      PurchaseController.new,
    );

/// The purchase flow of ADR-0011: intent on the server, the store's purchase
/// screen with the intent payload, the token to the server, entitlements
/// refreshed. A purchase the server has not confirmed stays in memory (and in
/// the store, which keeps the real record) and is sent again; the same token
/// sent twice is harmless.
class PurchaseController extends Notifier<PurchaseState> {
  BillingClient get _client => ref.read(billingClientProvider);
  BillingApi get _api => ref.read(billingApiProvider);

  /// A paid purchase the server has not confirmed. The only place a token
  /// lives besides the call that carries it.
  ({BillingPurchase purchase, String? payload})? _unconfirmed;

  /// Hashes (never the tokens) of purchases the server refused with 409 or
  /// 422 in this session, with the answer. Memory only. A refused purchase is
  /// never sent again: every bind costs the server-wide Bazaar call cap.
  final Map<String, PurchasePhase> _refused = {};

  int _epoch = 0;

  static String _tokenHash(String token) =>
      sha256.convert(utf8.encode(token)).toString();

  @override
  PurchaseState build() {
    final userId = ref.watch(
      authControllerProvider.select((auth) => auth.user?.id),
    );
    _epoch++;
    _unconfirmed = null;
    // Captured now: a provider may not be read while it is being disposed.
    final client = _client;
    ref.onDispose(() {
      unawaited(client.disconnect().catchError((Object _) {}));
    });
    return userId == null
        ? const PurchaseState(catalog: CatalogStatus.unavailable)
        : const PurchaseState();
  }

  bool _isCurrent(int epoch) => ref.mounted && epoch == _epoch;

  void _set({
    CatalogStatus? catalog,
    Map<String, SkuDetail>? details,
    PurchasePhase? phase,
    String? sku,
    ApiErrorCode? error,
    bool? storeHasMedia,
  }) {
    if (!ref.mounted) return;
    state = state.copyWith(
      catalog: catalog,
      details: details,
      phase: phase,
      sku: sku,
      error: error,
      storeHasMedia: storeHasMedia,
    );
  }

  /// Notes whether the store reports a media subscription.
  void _noteOwned(List<BillingPurchase> owned) =>
      _set(storeHasMedia: _ownedMedia(owned) != null);

  /// Opens the screen: store details, the server's state, and the restore of
  /// whatever the store says the user owns and the server does not know.
  Future<void> open() async {
    final epoch = _epoch;
    _set(catalog: CatalogStatus.loading);
    try {
      await _client.connect();
      final sold = await _api.products();
      final details = await _client.skuDetails(BillingSku.all);
      if (!_isCurrent(epoch)) return;
      final bySku = {
        for (final d in details)
          if (sold.contains(d.sku)) d.sku: d,
      };
      _set(
        catalog: bySku.isEmpty
            ? CatalogStatus.unavailable
            : CatalogStatus.ready,
        details: bySku,
      );
    } on BillingException catch (e) {
      _set(
        catalog: e.failure == BillingFailure.notAvailable
            ? CatalogStatus.unavailable
            : CatalogStatus.failed,
      );
      return;
    } on ApiException {
      _set(catalog: CatalogStatus.failed);
      return;
    }
    await ref.read(entitlementsProvider.notifier).refresh();
    if (!_isCurrent(epoch)) return;
    await _restore(epoch, quiet: true);
  }

  /// Buys [sku]. Does nothing while a purchase is running.
  Future<void> buy(String sku) async {
    if (state.busy) return;
    final epoch = _epoch;
    _set(phase: PurchasePhase.working, sku: sku);
    // A paid purchase waiting for the server goes first: it is the same
    // money, and a second charge for it is not possible anyway.
    final waiting = _unconfirmed;
    if (waiting != null && waiting.purchase.sku == sku) {
      await _bind(epoch, waiting.purchase, waiting.payload);
      return;
    }
    try {
      final owned = await _client.ownedPurchases();
      if (!_isCurrent(epoch)) return;
      _noteOwned(owned);
      // Already owned (a reinstall, a second phone): restore, do not buy.
      final same = _ownedSku(owned, sku);
      if (same != null) {
        await _bind(epoch, same, null);
        return;
      }
      // One media subscription at a time: a second plan would be a second
      // charge for time the user already has. Restore the one the store
      // reports instead.
      if (BillingSku.isSubscription(sku)) {
        final media = _ownedMedia(owned);
        if (media != null) {
          await _bind(epoch, media, null);
          return;
        }
        if (ref.read(entitlementsProvider).mediaActive) {
          _set(phase: PurchasePhase.idle);
          return;
        }
      }
      final intent = await _api.createIntent(sku);
      if (!_isCurrent(epoch)) return;
      final purchase = await _client.purchase(sku, payload: intent.payload);
      if (!_isCurrent(epoch)) return;
      await _bind(epoch, purchase, intent.payload);
    } on BillingException catch (e) {
      await _storeFailure(epoch, sku, e);
    } on ApiException catch (e) {
      // Before the store: nothing was charged.
      _set(phase: PurchasePhase.failed, error: e.code);
    }
  }

  /// Sends again what the server has not confirmed, or restores.
  Future<void> retry() async {
    if (state.busy) return;
    final epoch = _epoch;
    final waiting = _unconfirmed;
    if (waiting != null) {
      _set(phase: PurchasePhase.working, sku: waiting.purchase.sku);
      await _bind(epoch, waiting.purchase, waiting.payload);
      return;
    }
    await _restore(epoch, quiet: false);
  }

  Future<void> _storeFailure(
    int epoch,
    String sku,
    BillingException e,
  ) async {
    if (!_isCurrent(epoch)) return;
    switch (e.failure) {
      case BillingFailure.cancelled:
        _set(phase: PurchasePhase.cancelled);
      case BillingFailure.notAvailable:
        _set(phase: PurchasePhase.idle, catalog: CatalogStatus.unavailable);
      case BillingFailure.alreadyOwned:
      case BillingFailure.failed:
        // The store may have charged and then failed to tell us (or says the
        // user owns it): ask what is owned before calling it a failure.
        try {
          final owned = await _owned(sku);
          if (!_isCurrent(epoch)) return;
          if (owned != null) {
            await _bind(epoch, owned, null);
            return;
          }
        } on BillingException {
          // Fall through to the failure below.
        }
        _set(phase: PurchasePhase.failed, error: ApiErrorCode.unknown);
    }
  }

  /// The store's record of [sku], if the user owns it.
  Future<BillingPurchase?> _owned(String sku) async =>
      _ownedSku(await _client.ownedPurchases(), sku);

  static BillingPurchase? _ownedSku(List<BillingPurchase> owned, String sku) {
    for (final p in owned) {
      if (p.sku == sku) return p;
    }
    return null;
  }

  /// Any media subscription the store reports.
  static BillingPurchase? _ownedMedia(List<BillingPurchase> owned) {
    for (final p in owned) {
      if (BillingSku.isSubscription(p.sku)) return p;
    }
    return null;
  }

  /// The quiet restore of the app start: connects by itself and leaves the
  /// screen as it is when there is nothing to do.
  Future<void> restoreQuietly() async {
    final epoch = _epoch;
    try {
      await _client.connect();
    } on BillingException {
      return;
    }
    if (!_isCurrent(epoch)) return;
    await _restore(epoch, quiet: true);
  }

  /// Binds what the store says is owned and the entitlements do not cover.
  /// [quiet]: nothing to restore leaves the screen as it is, and a refusal
  /// by the server is remembered without a banner. A quiet restore does not
  /// run before the entitlements have loaded: it would send purchases the
  /// server already knows, and every call costs the Bazaar call cap.
  Future<void> _restore(int epoch, {required bool quiet}) async {
    if (state.busy) return;
    if (quiet && !ref.read(entitlementsProvider).loaded) return;
    final List<BillingPurchase> owned;
    try {
      owned = await _client.ownedPurchases();
    } on BillingException {
      if (!quiet) _set(phase: PurchasePhase.failed, error: ApiErrorCode.unknown);
      return;
    }
    if (!_isCurrent(epoch)) return;
    _noteOwned(owned);
    final have = ref.read(entitlementsProvider);
    final missing = [
      for (final p in owned)
        if (BillingSku.all.contains(p.sku) &&
            !(p.sku == BillingSku.chatUnlock
                ? have.chatActive
                : have.mediaActive) &&
            !(quiet && _refused.containsKey(_tokenHash(p.token))))
          p,
    ];
    if (missing.isEmpty) {
      if (!quiet) _set(phase: PurchasePhase.done);
      return;
    }
    _set(phase: PurchasePhase.working);
    for (final purchase in missing) {
      final done = await _bind(epoch, purchase, null, quiet: quiet);
      if (done) continue;
      if (!_isCurrent(epoch)) return;
      // A refusal does not stop a quiet restore; any other answer needs the
      // user or a later retry.
      if (quiet && _refused.containsKey(_tokenHash(purchase.token))) continue;
      return;
    }
    if (quiet && state.phase == PurchasePhase.working) {
      _set(phase: PurchasePhase.idle);
    }
  }

  /// Sends the purchase to the server. True when it is confirmed.
  Future<bool> _bind(
    int epoch,
    BillingPurchase purchase,
    String? payload, {
    bool quiet = false,
  }) async {
    final hash = _tokenHash(purchase.token);
    final refused = _refused[hash];
    if (refused != null) {
      // The server already said no to this one: no call, same answer.
      _unconfirmed = null;
      _set(phase: quiet ? PurchasePhase.idle : refused, sku: purchase.sku);
      return false;
    }
    _unconfirmed = (purchase: purchase, payload: payload);
    _set(phase: PurchasePhase.working, sku: purchase.sku);
    try {
      final entitlements = await _api.bindPurchase(
        sku: purchase.sku,
        token: purchase.token,
        payload: payload,
      );
      if (!_isCurrent(epoch)) return false;
      _unconfirmed = null;
      ref.read(entitlementsProvider.notifier).apply(entitlements);
      _set(phase: PurchasePhase.done);
      return true;
    } on ApiException catch (e) {
      if (!_isCurrent(epoch)) return false;
      switch (e.code) {
        case ApiErrorCode.purchaseBoundToAnotherAccount:
          _unconfirmed = null;
          _refused[hash] = PurchasePhase.conflict;
          _set(phase: quiet ? PurchasePhase.idle : PurchasePhase.conflict);
        case ApiErrorCode.purchaseNotValid:
        case ApiErrorCode.purchaseNotFound:
        case ApiErrorCode.unknownSku:
        case ApiErrorCode.validation:
          _unconfirmed = null;
          _refused[hash] = PurchasePhase.rejected;
          _set(phase: quiet ? PurchasePhase.idle : PurchasePhase.rejected);
        default:
          // 503, 429, no network, anything unexpected: the purchase is paid
          // and kept; the server answers later. Never "failed".
          _set(phase: PurchasePhase.pending);
      }
      return false;
    }
  }
}

/// Once per sign-in, when the entitlements have loaded: restores what the
/// store says is owned and the server does not know (a reinstall, a second
/// phone), without a screen. Only a build that can sell does anything. Keep
/// it alive from the app root.
final billingStartupProvider = Provider<void>((ref) {
  if (!ref.read(billingClientProvider).supported) return;
  ref.listen(entitlementsProvider.select((e) => e.loaded), (_, loaded) {
    if (!loaded) return;
    // The controller disposes itself (and the store connection) when this
    // subscription closes and no screen is using it.
    final hold = ref.listen(purchaseControllerProvider, (_, _) {});
    unawaited(
      ref
          .read(purchaseControllerProvider.notifier)
          .restoreQuietly()
          .catchError((Object _) {})
          .whenComplete(hold.close),
    );
  }, fireImmediately: true);
});
