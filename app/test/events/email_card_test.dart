import 'package:dongino/api/api_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/events/email_reminder_card.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

const _card = 'برای بازیابی رمز یک ایمیل اضافه کن';

class _PendingEmail extends AuthController {
  @override
  AuthState build() => AuthState.signedIn(
    user: Me.fromJson(meJson(email: null, pendingEmail: 'a@example.org')),
  );
}

void main() {
  setUpAll(loadAppFonts);

  final now = DateTime(2026, 12, 19, 10);
  late MemoryKeyValueStore kv;

  Future<void> pump(
    WidgetTester tester, {
    DateTime? at,
    AuthController Function()? auth,
  }) {
    final overrides = [
      ...fakeBackendOverrides(
        FakeAdapter((r) => errorBody(500, 'unexpected')),
        kv: kv,
      ),
      authControllerProvider.overrideWith(auth ?? NeedsEmailAuthController.new),
      emailCardClockProvider.overrideWithValue(() => at ?? now),
    ];
    return pumpApp(tester, overrides: overrides);
  }

  setUp(() => kv = MemoryKeyValueStore());

  testWidgets('shows for an account without a verified email', (tester) async {
    await pump(tester);
    expect(find.text(_card), findsOneWidget);
    expect(find.text('افزودن'), findsOneWidget);
    expect(find.text('بعداً'), findsOneWidget);
  });

  testWidgets('also while a code is pending', (tester) async {
    await pump(tester, auth: _PendingEmail.new);
    expect(find.text(_card), findsOneWidget);
  });

  testWidgets('not for an account with a verified email', (tester) async {
    await pump(tester, auth: SignedInAuthController.new);
    expect(find.text(_card), findsNothing);
    // Nothing was read from storage either.
    expect(kv.data, isEmpty);
  });

  testWidgets('"Add" opens the email page', (tester) async {
    await pump(tester);
    await tester.tap(find.text('افزودن'));
    await tester.pumpAndSettle();
    expect(find.text('ارسال کد تأیید'), findsOneWidget);
    expect(find.text(_card), findsNothing);
  });

  testWidgets('"Later" hides it for 7 days, then it comes back', (
    tester,
  ) async {
    await pump(tester);
    await tester.tap(find.text('بعداً'));
    await tester.pumpAndSettle();
    expect(find.text(_card), findsNothing);
    final stored = kv.data[SessionStore.emailCardHiddenUntilKey];
    expect(
      DateTime.fromMillisecondsSinceEpoch(int.parse(stored!)),
      now.add(const Duration(days: 7)),
    );

  });

  // A later run of the app, with the hide time written by "Later" at [now].
  void hiddenAtNow() => kv.data[SessionStore.emailCardHiddenUntilKey] =
      '${now.add(kEmailCardHideFor).millisecondsSinceEpoch}';

  testWidgets('six days later it is still hidden', (tester) async {
    hiddenAtNow();
    await pump(tester, at: now.add(const Duration(days: 6)));
    expect(find.text(_card), findsNothing);
  });

  testWidgets('seven days later it is back', (tester) async {
    hiddenAtNow();
    await pump(tester, at: now.add(const Duration(days: 7, minutes: 1)));
    expect(find.text(_card), findsOneWidget);
  });

  testWidgets('an unreadable stored time shows the card', (tester) async {
    kv.data[SessionStore.emailCardHiddenUntilKey] = 'not a number';
    await pump(tester);
    expect(find.text(_card), findsOneWidget);
  });

  testWidgets('the hide time is not a secret and goes with the session', (
    tester,
  ) async {
    kv.data[SessionStore.emailCardHiddenUntilKey] = '123';
    kv.data[SessionStore.refreshTokenKey] = 'odr1_x';
    await SessionStore(kv).clearSession();
    expect(kv.data.containsKey(SessionStore.emailCardHiddenUntilKey), isFalse);
  });
}
