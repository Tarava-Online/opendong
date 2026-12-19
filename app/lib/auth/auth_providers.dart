import 'dart:async';
import 'dart:typed_data';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../api/api_models.dart';
import '../api/auth_api.dart';
import '../api/auth_interceptor.dart';
import '../chat/store/chat_store_directory.dart';
import '../chat/store/encrypted_chat_store.dart';
import '../config/app_config.dart';
import '../events/map_cache.dart';
import '../files/gallery_seen_store.dart';
import '../files/photo_store.dart';
import '../files/picture_cache.dart';
import '../push/push_registration.dart';
import 'session_store.dart';

final secureKeyValueStoreProvider = Provider<SecureKeyValueStore>(
  (ref) => const FlutterSecureKeyValueStore(),
);

final sessionStoreProvider = Provider<SessionStore>(
  (ref) => SessionStore(ref.watch(secureKeyValueStoreProvider)),
);

/// The label shown in the user's session list: the phone model, 1..64 chars.
final deviceNameProvider = Provider<Future<String> Function()>((ref) {
  return () async {
    var name = '';
    try {
      name = (await DeviceInfoPlugin().androidInfo).model.trim();
    } on Object {
      // Fall through to the generic label.
    }
    if (name.isEmpty) name = 'Android';
    return name.length > 64 ? name.substring(0, 64) : name;
  };
});

final dioProvider = Provider<Dio>((ref) {
  final dio = Dio(
    BaseOptions(
      baseUrl: AppConfig.apiBaseUrl,
      connectTimeout: const Duration(seconds: 15),
      receiveTimeout: const Duration(seconds: 30),
      sendTimeout: const Duration(seconds: 30),
      responseType: ResponseType.json,
      headers: {'Accept': 'application/json'},
    ),
  );
  ref.onDispose(dio.close);
  return dio;
});

final authApiProvider = Provider<AuthApi>((ref) {
  final dio = ref.watch(dioProvider);
  final api = AuthApi(dio);
  dio.interceptors.add(
    AuthInterceptor(
      dio: dio,
      session: ref.watch(sessionStoreProvider),
      refresh: (refreshToken, deviceId) =>
          api.refresh(refreshToken: refreshToken, deviceId: deviceId),
      onSessionExpired: () {
        unawaited(ref.read(authControllerProvider.notifier).sessionExpired());
      },
    ),
  );
  return api;
});

enum AuthStatus { unknown, signedOut, signedIn }

/// In-memory auth state. The profile (including the email) is never persisted.
class AuthState {
  const AuthState._(this.status, {this.user, this.profileFailed = false});

  const AuthState.unknown() : this._(AuthStatus.unknown);
  const AuthState.signedOut() : this._(AuthStatus.signedOut);
  const AuthState.signedIn({Me? user, bool profileFailed = false})
    : this._(AuthStatus.signedIn, user: user, profileFailed: profileFailed);

  final AuthStatus status;

  /// Null while the profile has not been fetched yet (e.g. offline start).
  final Me? user;

  /// The last attempt to fetch the profile failed; the user can retry.
  final bool profileFailed;

  /// Signed in, but whether the email step is done is not known yet: the shell
  /// stays closed until the profile has been loaded.
  bool get needsProfile => status == AuthStatus.signedIn && user == null;

  /// The app enforces the email step: a loaded profile without a verified
  /// email must complete it before anything else.
  bool get needsEmail => status == AuthStatus.signedIn && user != null && user!.email == null;
}

final authControllerProvider = NotifierProvider<AuthController, AuthState>(
  AuthController.new,
);

class AuthController extends Notifier<AuthState> {
  AuthApi get _api => ref.read(authApiProvider);
  SessionStore get _session => ref.read(sessionStoreProvider);

  Future<void>? _profileLoad;

  /// Counts profile changes, so that a slow re-fetch cannot overwrite a newer
  /// profile.
  int _userRevision = 0;

  @override
  AuthState build() {
    Future.microtask(_bootstrap);
    return const AuthState.unknown();
  }

  /// A stored refresh token means "signed in": the access token is fetched
  /// lazily by the interceptor on the first 401. Offline start stays signed in,
  /// but waits for the profile before the app opens.
  Future<void> _bootstrap() async {
    final refreshToken = await _session.readRefreshToken();
    if (!ref.mounted) return;
    if (refreshToken == null) {
      // A logout cut short may have left the distributor registered.
      unawaited(_releasePush());
      state = const AuthState.signedOut();
      // Nobody is signed in: no chat file or key may exist (a crash, a kill or
      // a failed wipe can leave them). Awaited, so it is done when this ends.
      await _wipeChatLeftovers();
      if (!ref.mounted || state.status != AuthStatus.signedOut) return;
      await ref.read(pictureCacheProvider).clear();
      await ref.read(photoStoreProvider).clear();
      return;
    }
    state = const AuthState.signedIn();
    await loadProfile();
  }

  /// Fetches the missing profile; calls made while one is running share it.
  Future<void> loadProfile() =>
      _profileLoad ??= _loadProfile().whenComplete(() => _profileLoad = null);

  Future<void> _loadProfile() async {
    if (!state.needsProfile) return;
    final generation = _session.generation;
    bool isCurrent() =>
        ref.mounted && state.needsProfile && generation == _session.generation;
    state = const AuthState.signedIn();
    try {
      final me = await _api.me();
      if (isCurrent()) state = AuthState.signedIn(user: me);
    } on ApiException {
      // invalid_token already moved us to signed-out via sessionExpired();
      // anything else (offline, 503) keeps the stored session.
      if (isCurrent()) state = const AuthState.signedIn(profileFailed: true);
    }
  }

  Future<DeviceInfo> _device() async => DeviceInfo(
    deviceId: await _session.deviceId(),
    name: await ref.read(deviceNameProvider)(),
  );

  Future<void> login({required String phone, required String password}) async {
    final result = await _api.login(
      phone: phone,
      password: password,
      device: await _device(),
    );
    await _start(result);
  }

  Future<void> signup({
    required String phone,
    required String displayName,
    required String password,
  }) async {
    final result = await _api.signup(
      phone: phone,
      password: password,
      displayName: displayName,
      device: await _device(),
    );
    await _start(result);
  }

  /// Step 1 of a password reset: ask for the emailed code. The server answers
  /// the same for every number.
  Future<void> recoverRequest({required String phone}) =>
      _api.recoverRequest(phone: phone);

  /// Step 2: set the new password with the emailed [code]; signs the user in.
  Future<void> recover({
    required String phone,
    required String code,
    required String newPassword,
  }) async {
    final result = await _api.recover(
      phone: phone,
      code: code,
      newPassword: newPassword,
      device: await _device(),
    );
    await _start(result);
  }

  Future<void> _start(AuthResult result) async {
    await _session.saveTokens(result.tokens);
    state = AuthState.signedIn(user: result.user);
  }

  /// Sends a verification code to [email]; the profile then shows it as
  /// `pending_email`.
  Future<void> setEmail(String email, {required String currentPassword}) =>
      _applyProfile(
        () => _api.setEmail(email: email, currentPassword: currentPassword),
      );

  /// Confirms the pending email. On success the router lets the user in.
  Future<void> verifyEmail(String code) =>
      _applyProfile(() => _api.verifyEmail(code: code));

  /// Re-fetches the loaded profile (its `avatar_url` expires). A failure keeps
  /// the profile already shown.
  Future<void> refreshProfile() async {
    if (state.user == null) return;
    final generation = _session.generation;
    final revision = _userRevision;
    try {
      final me = await _api.me();
      if (ref.mounted &&
          generation == _session.generation &&
          revision == _userRevision) {
        _updateUser(me);
      }
    } on ApiException {
      // Keep what is shown; an expired session is handled by the interceptor.
    }
  }

  /// Confirms the age of the account, then reads the profile again.
  Future<void> confirmAdult() async {
    await _api.confirmAdult();
    await refreshProfile();
  }

  /// Takes the age confirmation back, then reads the profile again.
  Future<void> withdrawAdult() async {
    await _api.withdrawAdult();
    await refreshProfile();
  }

  Future<void> updateProfile(Map<String, String?> changes) =>
      _applyProfile(() => _api.updateMe(changes));

  Future<void> uploadAvatar(Uint8List bytes) =>
      _applyProfile(() => _api.uploadAvatar(bytes));

  Future<void> removeAvatar() => _applyProfile(() async {
    await _api.deleteAvatar();
    // 204: there is nothing to read back.
    return ref.mounted ? state.user?.withoutAvatar() : null;
  });

  /// Runs a call that answers with the new profile. The answer is dropped when
  /// its session ended in the meantime.
  Future<void> _applyProfile(Future<Me?> Function() call) async {
    final generation = _session.generation;
    final me = await call();
    if (me != null && ref.mounted && generation == _session.generation) {
      _updateUser(me);
    }
  }

  void _updateUser(Me me) {
    if (ref.mounted && state.status == AuthStatus.signedIn) {
      _userRevision++;
      state = AuthState.signedIn(user: me);
    }
  }

  /// Deletes the account, then clears the local session (the server has already
  /// revoked it, so there is no logout call).
  Future<void> deleteAccount({
    required String password,
    bool confirmBalance = false,
  }) async {
    final session = _session;
    final generation = session.generation;
    await _api.deleteAccount(
      password: password,
      confirmBalance: confirmBalance,
    );
    if (generation != session.generation) return;
    await session.clearSession();
    await _endSession();
  }

  /// Revokes the session on the server (best effort) and clears it locally.
  ///
  /// A token refresh still in flight is ignored rather than waited for:
  /// [SessionStore] stops persisting as soon as logout starts, and clearing the
  /// session makes any later result stale.
  Future<void> logout() async {
    final session = _session..beginLogout();
    // While the session is still valid.
    final push = ref.read(pushRegistrationProvider);
    if (push != null) await push.endSession(deleteSubscription: true);
    try {
      await _api.logout();
    } on ApiException {
      // The local session is cleared either way.
    }
    await session.clearSession();
    await _endSession();
  }

  /// The signed-in session is over: drops what it left on disk outside the
  /// session store, chat database and key included.
  Future<void> _endSession() async {
    if (!ref.mounted) return;
    unawaited(ref.read(mapTileCacheProvider).clear());
    unawaited(ref.read(pictureCacheProvider).clear());
    unawaited(ref.read(photoStoreProvider).clear());
    unawaited(
      GallerySeenStore(ref.read(secureKeyValueStoreProvider)).clear(),
    );
    // Expiry and account deletion: the server drops the subscription with the
    // session (or the sender does), only the phone is left to do.
    unawaited(_releasePush());
    state = const AuthState.signedOut();
    // The chat session wipes its own store when it is torn down, but a session
    // that never got a profile (a cold start whose token was rejected) never
    // had one, and a wipe can fail: so everything is cleared here too, awaited.
    await _wipeChatLeftovers();
  }

  /// Removes every chat database and key (nobody is signed in). A failure
  /// leaves a marker that the next start retries; it never blocks signing out.
  Future<void> _wipeChatLeftovers() async {
    try {
      final locate = ref.read(chatStoreDirectoryProvider);
      final storage = ref.read(secureKeyValueStoreProvider);
      await EncryptedChatStore.wipeLeftovers(await locate(), storage);
    } catch (_) {
      // Nothing to report here: the marker (or the next start) covers it.
    }
  }

  Future<void> _releasePush() async {
    await ref
        .read(pushRegistrationProvider)
        ?.endSession(deleteSubscription: false);
  }

  /// Called by the interceptor when the refresh token was rejected.
  Future<void> sessionExpired() => _endSession();
}
