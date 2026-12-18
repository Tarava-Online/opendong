import 'dart:async';

import 'package:flutter/widgets.dart' show AppLifecycleListener;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../auth/auth_providers.dart';
import 'push_platform.dart';
import 'push_registration.dart';

enum PushAvailability {
  /// No push on this platform, or nobody is signed in: nothing is shown.
  unsupported,
  loading,

  /// The server is older or has push switched off.
  unavailable,

  /// The server could not be asked.
  failed,
  ready,
}

enum PushProblem {
  permissionDenied,
  noDistributor,

  /// The distributor uses a push server that is not allowed.
  invalidEndpoint,
  registrationFailed,
}

class PushState {
  const PushState({
    required this.availability,
    this.on = false,
    this.busy = false,
    this.servers = const [],
    this.receivers = const [],
    this.builtIn = false,
    this.instant = false,
    this.problem,
    this.error,
  });

  final PushAvailability availability;

  /// This session has a subscription.
  final bool on;
  final bool busy;
  final List<String> servers;

  /// What can deliver here: installed distributor apps and, with
  /// [builtInDistributorName], the app itself.
  final List<String> receivers;

  /// The app receives by itself (meaningful while [on]).
  final bool builtIn;

  /// The built-in receiver keeps a connection open (meaningful while [on] and
  /// [builtIn]).
  final bool instant;
  final PushProblem? problem;
  final ApiException? error;
}

/// Lets the user choose among several distributor apps; null = cancelled.
typedef PickDistributor = Future<String?> Function(List<String> distributors);

final pushControllerProvider = NotifierProvider<PushController, PushState>(
  PushController.new,
);

/// The on/off setting of this device. Nothing is registered until the user
/// turns it on.
class PushController extends Notifier<PushState>
    implements PushDistributorListener {
  /// How long turning on waits for the distributor.
  static const endpointTimeout = Duration(seconds: 30);

  /// Changes with the signed-in account: answers for an earlier one are
  /// dropped.
  int _epoch = 0;
  bool _signedIn = false;

  /// Set while turning on waits for the endpoint.
  Completer<PushEndpointData?>? _waiting;

  PushPlatform get _platform => ref.read(pushPlatformProvider)!;
  PushRegistration get _registration => ref.read(pushRegistrationProvider)!;

  @override
  PushState build() {
    final platform = ref.watch(pushPlatformProvider);
    final userId = ref.watch(
      authControllerProvider.select(
        (auth) => auth.status == AuthStatus.signedIn && !auth.needsEmail
            ? auth.user?.id
            : null,
      ),
    );
    _epoch++;
    _complete(null);
    _signedIn = platform != null && userId != null;
    platform?.distributor.listener = this;
    if (!_signedIn) {
      return const PushState(availability: PushAvailability.unsupported);
    }
    final lifecycle = AppLifecycleListener(
      onResume: () => unawaited(_checkNow()),
    );
    ref.onDispose(lifecycle.dispose);
    ref.read(pushRegistrationProvider)?.open();
    Future.microtask(refresh);
    return const PushState(availability: PushAvailability.loading);
  }

  bool _isCurrent(int epoch) => ref.mounted && epoch == _epoch;

  /// Replaces the state; [busy], [problem] and [error] are cleared unless given.
  void _set({
    PushAvailability? availability,
    bool? on,
    bool busy = false,
    List<String>? servers,
    List<String>? receivers,
    bool? builtIn,
    bool? instant,
    PushProblem? problem,
    ApiException? error,
  }) {
    state = PushState(
      availability: availability ?? state.availability,
      on: on ?? state.on,
      busy: busy,
      servers: servers ?? state.servers,
      receivers: receivers ?? state.receivers,
      builtIn: builtIn ?? state.builtIn,
      instant: instant ?? state.instant,
      problem: problem,
      error: error,
    );
  }

  /// Empty when the phone cannot be asked.
  Future<List<String>> _receivers() async {
    try {
      return await _platform.distributor.distributors();
    } on Exception {
      return const [];
    }
  }

  Future<bool> _usesBuiltIn() async {
    try {
      return await _platform.distributor.current() == builtInDistributorName;
    } on Exception {
      return false;
    }
  }

  Future<bool> _usesInstant() async {
    if (_platform.distributor case final BuiltInReceiver own) {
      try {
        return await own.instant();
      } on Exception {
        return false;
      }
    }
    return false;
  }

  /// The connection that is kept open, for the built-in receiver only.
  Future<void> setInstant(bool on) async {
    if (!state.on || !state.builtIn || state.busy) return;
    final distributor = _platform.distributor;
    if (distributor is! BuiltInReceiver) return;
    final own = distributor as BuiltInReceiver;
    final epoch = _epoch;
    _set(busy: true);
    try {
      await own.setInstant(on);
    } on Exception {
      // What is stored says how it ended.
    }
    final instant = await _usesInstant();
    if (_isCurrent(epoch)) _set(instant: instant);
  }

  /// The built-in receiver looks for messages while the app is open too.
  Future<void> _checkNow() async {
    if (!ref.mounted || !_signedIn) return;
    if (_platform.distributor case final BuiltInReceiver own) {
      try {
        await own.resume();
      } on Object {
        // The periodic job tries again.
      }
    }
  }

  /// Asks the server for the setting. When it is on, registers again, so that a
  /// new endpoint of the distributor reaches the server.
  Future<void> refresh() async {
    if (!ref.mounted || !_signedIn || state.busy) return;
    final epoch = _epoch;
    try {
      final status = await ref.read(pushApiProvider).status();
      if (!_isCurrent(epoch) || state.busy) return;
      if (_platform.distributor case final BuiltInReceiver own) {
        own.appServer = status.appServer;
      }
      if (!status.enabled) {
        _set(
          availability: PushAvailability.unavailable,
          on: false,
          receivers: const [],
        );
        await _dropLeftover(epoch);
        return;
      }
      final receivers = await _receivers();
      final builtIn = await _usesBuiltIn();
      final instant = builtIn && await _usesInstant();
      if (!_isCurrent(epoch) || state.busy) return;
      _set(
        availability: PushAvailability.ready,
        on: status.subscribed,
        servers: status.servers,
        receivers: receivers,
        builtIn: builtIn,
        instant: instant,
        problem: status.subscribed ? null : state.problem,
      );
      if (status.subscribed) {
        await _registerAgain(epoch);
      } else {
        await _dropLeftover(epoch);
      }
    } on ApiException catch (e) {
      if (!_isCurrent(epoch) || state.busy) return;
      if (e.statusCode == 404) {
        _set(availability: PushAvailability.unavailable, on: false);
      } else if (state.availability != PushAvailability.ready) {
        _set(availability: PushAvailability.failed);
      }
    }
  }

  Future<void> _registerAgain(int epoch) async {
    try {
      final distributor = _platform.distributor;
      await distributor.start();
      final current = await distributor.current();
      if (!_isCurrent(epoch) || state.busy || !state.on) return;
      if (current != null) {
        await distributor.register();
        await _checkNow();
        return;
      }
      final installed = await distributor.distributors();
      if (!_isCurrent(epoch) || state.busy || !state.on) return;
      // The distributor app was removed: nothing can arrive any more.
      if (!installed.any((name) => name != builtInDistributorName)) {
        await _switchOff(
          installed.isEmpty ? PushProblem.noDistributor : null,
        );
      }
    } on Exception {
      // Tried again at the next start.
    }
  }

  /// A registration the server does not know about is removed.
  Future<void> _dropLeftover(int epoch) async {
    try {
      final distributor = _platform.distributor;
      final current = await distributor.current();
      if (current == null || !_isCurrent(epoch) || state.busy || state.on) {
        return;
      }
      await distributor.unregister();
    } on Exception {
      // Harmless: the server does not send to it.
    }
  }

  Future<void> turnOn(PickDistributor pick) async {
    if (state.availability != PushAvailability.ready ||
        state.busy ||
        state.on) {
      return;
    }
    final epoch = _epoch;
    final platform = _platform;
    final registration = _registration;
    final session = registration.epoch;
    _set(busy: true);
    try {
      final allowed = await platform.notifications.requestPermission();
      if (!_isCurrent(epoch)) return;
      if (!allowed) {
        _set(problem: PushProblem.permissionDenied);
        return;
      }
      final distributor = platform.distributor;
      await distributor.start();
      final installed = await distributor.distributors();
      if (!_isCurrent(epoch)) return;
      if (installed.isEmpty) {
        _set(problem: PushProblem.noDistributor, receivers: installed);
        return;
      }
      final chosen = installed.length == 1
          ? installed.single
          : await pick(installed);
      if (!_isCurrent(epoch)) return;
      // Cancelled, or logging out meanwhile.
      if (chosen == null || registration.epoch != session) {
        _set();
        return;
      }
      await distributor.use(chosen);
      final waiting = _waiting = Completer<PushEndpointData?>();
      final PushEndpointData? endpoint;
      try {
        await distributor.register();
        endpoint = await waiting.future.timeout(
          endpointTimeout,
          onTimeout: () => null,
        );
      } finally {
        if (identical(_waiting, waiting)) _waiting = null;
      }
      if (!_isCurrent(epoch)) return;
      if (endpoint == null) {
        await registration.release(deleteSubscription: false);
        if (_isCurrent(epoch)) _set(problem: PushProblem.registrationFailed);
        return;
      }
      final stored = await registration.upload(endpoint, epoch: session);
      if (!_isCurrent(epoch)) return;
      _set(
        on: stored,
        receivers: installed,
        builtIn: chosen == builtInDistributorName,
        instant: false,
      );
    } on ApiException catch (e) {
      if (!_isCurrent(epoch)) return;
      // The answer may be lost after the server stored it: delete as well.
      await registration.release(deleteSubscription: true);
      if (!_isCurrent(epoch)) return;
      if (e.code == ApiErrorCode.invalidPushEndpoint) {
        _set(problem: PushProblem.invalidEndpoint);
      } else if (e.code == ApiErrorCode.pushDisabled || e.statusCode == 404) {
        _set(availability: PushAvailability.unavailable);
      } else {
        _set(error: e);
      }
    } on Exception {
      // A plugin failed.
      if (!_isCurrent(epoch)) return;
      await registration.release(deleteSubscription: false);
      if (_isCurrent(epoch)) _set(problem: PushProblem.registrationFailed);
    }
  }

  /// Stays on when the server cannot be told: it would go on sending.
  Future<void> turnOff() async {
    if (!state.on || state.busy) return;
    final epoch = _epoch;
    final registration = _registration;
    _set(busy: true);
    try {
      await registration.unsubscribe();
    } on ApiException catch (e) {
      if (_isCurrent(epoch)) _set(error: e);
      return;
    }
    await registration.release(deleteSubscription: false);
    if (_isCurrent(epoch)) _set(on: false, instant: false);
  }

  Future<void> _switchOff(PushProblem? problem) async {
    final epoch = _epoch;
    _set(busy: true);
    await _registration.release(deleteSubscription: true);
    if (_isCurrent(epoch)) _set(on: false, instant: false, problem: problem);
  }

  void _complete(PushEndpointData? endpoint) {
    final waiting = _waiting;
    if (waiting != null && !waiting.isCompleted) waiting.complete(endpoint);
  }

  @override
  void onEndpoint(PushEndpointData endpoint) {
    if (!ref.mounted || !_signedIn) return;
    if (_waiting != null) {
      _complete(endpoint);
      return;
    }
    if (!state.on || state.busy) return;
    unawaited(_sendAgain(endpoint));
  }

  Future<void> _sendAgain(PushEndpointData endpoint) async {
    final epoch = _epoch;
    final registration = _registration;
    try {
      await registration.upload(endpoint, epoch: registration.epoch);
    } on ApiException catch (e) {
      if (!_isCurrent(epoch) || !state.on || state.busy) return;
      if (e.code == ApiErrorCode.invalidPushEndpoint) {
        await _switchOff(PushProblem.invalidEndpoint);
      } else if (e.code == ApiErrorCode.pushDisabled) {
        await _switchOff(null);
        if (_isCurrent(epoch)) {
          _set(availability: PushAvailability.unavailable);
        }
      }
      // Anything else: sent again at the next start.
    }
  }

  @override
  void onRegistrationFailed() => _complete(null);

  @override
  void onUnregistered() {
    if (!ref.mounted || !_signedIn) return;
    if (_waiting != null) {
      _complete(null);
    } else if (state.on && !state.busy) {
      unawaited(_switchOff(null));
    }
  }
}
