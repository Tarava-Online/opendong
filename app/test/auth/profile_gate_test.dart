import 'dart:ui';

import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/router/app_router.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

const _retry = 'تلاش دوباره';
const _shell = 'دورهمی‌ها';
const _emailStep = 'ارسال کد تأیید';

void main() {
  setUpAll(loadAppFonts);

  test('signed in without a loaded profile never reaches the shell', () {
    for (final state in const [
      AuthState.signedIn(),
      AuthState.signedIn(profileFailed: true),
    ]) {
      for (final location in [
        AppRoutes.events,
        AppRoutes.settlement,
        AppRoutes.profile,
        AppRoutes.emailSetup,
        AppRoutes.splash,
        AppRoutes.login,
      ]) {
        expect(
          AppRoutes.redirectFor(state, location),
          AppRoutes.profileGate,
          reason: location,
        );
      }
      expect(AppRoutes.redirectFor(state, AppRoutes.profileGate), isNull);
    }
    // Once loaded, the gate is left.
    expect(
      AppRoutes.redirectFor(
        AuthState.signedIn(user: testMe),
        AppRoutes.profileGate,
      ),
      AppRoutes.events,
    );
  });

  // `/v1/me` answers 503 until [meResponse] is replaced.
  late Map<String, Object?>? meResponse;
  late FakeAdapter adapter;
  late MemoryKeyValueStore kv;

  Future<void> startWithFailingProfile(WidgetTester tester) async {
    meResponse = null;
    adapter = FakeAdapter((r) {
      if (r.path == '/v1/auth/logout') return jsonBody(204, null);
      final me = meResponse;
      return me == null ? errorBody(503, 'unavailable') : jsonBody(200, me);
    });
    kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
    await pumpApp(tester, overrides: fakeBackendOverrides(adapter, kv: kv));
    expect(find.text(_retry), findsOneWidget);
    expect(find.text('خروج'), findsOneWidget);
    expect(find.text(_shell), findsNothing);
    expect(find.text(_emailStep), findsNothing);
  }

  testWidgets('/v1/me failure shows retry; a failed retry stays; success with '
      'a verified email opens the shell', (tester) async {
    await startWithFailingProfile(tester);

    await tester.tap(find.text(_retry));
    await tester.pumpAndSettle();
    expect(adapter.count('/v1/me'), 2);
    expect(find.text(_retry), findsOneWidget);
    expect(find.text(_shell), findsNothing);

    meResponse = meJson();
    await tester.tap(find.text(_retry));
    await tester.pumpAndSettle();
    expect(find.text(_shell), findsWidgets);
    expect(find.text(_retry), findsNothing);
  });

  testWidgets('retry that finds no email goes to the email step', (
    tester,
  ) async {
    await startWithFailingProfile(tester);
    meResponse = meJson(email: null);
    await tester.tap(find.text(_retry));
    await tester.pumpAndSettle();
    expect(find.text(_emailStep), findsOneWidget);
    expect(find.text(_shell), findsNothing);
  });

  testWidgets('resuming the app retries the profile', (tester) async {
    await startWithFailingProfile(tester);
    meResponse = meJson();
    for (final state in [
      AppLifecycleState.inactive,
      AppLifecycleState.hidden,
      AppLifecycleState.paused,
      AppLifecycleState.hidden,
      AppLifecycleState.inactive,
      AppLifecycleState.resumed,
    ]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pumpAndSettle();
    expect(adapter.count('/v1/me'), 2);
    expect(find.text(_shell), findsWidgets);
  });

  testWidgets('log out is available on the retry screen', (tester) async {
    await startWithFailingProfile(tester);
    await tester.tap(find.text('خروج'));
    await tester.pumpAndSettle();
    expect(adapter.count('/v1/auth/logout'), 1);
    expect(find.text('ورود به دونگینو'), findsOneWidget);
    expect(kv.data.containsKey(SessionStore.refreshTokenKey), isFalse);
  });
}
