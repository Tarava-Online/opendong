import 'package:dio/dio.dart' show ResponseBody;
import 'package:dongino/api/api_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/auth/email_setup_screen.dart';
import 'package:dongino/features/auth/login_screen.dart';
import 'package:dongino/router/app_router.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/test_app.dart';

List<EditableText> _fields(WidgetTester tester) =>
    tester.widgetList<EditableText>(find.byType(EditableText)).toList();

/// Records `TextInput.finishAutofillContext` calls (replaces the test text
/// input handler, so call it after all text was entered).
List<dynamic> _recordAutofillFinish(WidgetTester tester) {
  final calls = <dynamic>[];
  tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
    SystemChannels.textInput,
    (call) async {
      if (call.method == 'TextInput.finishAutofillContext') {
        calls.add(call.arguments);
      }
      return null;
    },
  );
  addTearDown(
    () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      SystemChannels.textInput,
      null,
    ),
  );
  return calls;
}

/// Fills stage 1 of the email step and sends it.
Future<void> _sendEmail(
  WidgetTester tester,
  String email, {
  String password = 'my password 1',
}) async {
  await tester.enterText(find.byType(EditableText).at(0), email);
  await tester.enterText(find.byType(EditableText).at(1), password);
  await tester.ensureVisible(find.text('ارسال کد تأیید'));
  await tester.tap(find.text('ارسال کد تأیید'));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 50));
}

void main() {
  setUpAll(loadAppFonts);

  group('login', () {
    testWidgets('empty fields show validation errors and send nothing', (
      tester,
    ) async {
      final adapter = FakeAdapter((r) => errorBody(500, 'unknown'));
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(adapter),
      );
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
      expect(find.text('این فیلد الزامی است'), findsNWidgets(2));
      expect(adapter.requests, isEmpty);
    });

    testWidgets('autofill hints and credential-field flags', (tester) async {
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(FakeAdapter((r) => errorBody(500, 'x'))),
      );
      expect(find.byType(AutofillGroup), findsOneWidget);
      final fields = _fields(tester);
      expect(fields[0].autofillHints, [
        AutofillHints.telephoneNumber,
        AutofillHints.username,
      ]);
      expect(fields[0].keyboardType, TextInputType.phone);
      expect(fields[1].autofillHints, [AutofillHints.password]);
      expect(fields[1].obscureText, isTrue);
      expect(fields[1].enableSuggestions, isFalse);
      expect(fields[1].autocorrect, isFalse);
      // The save checkbox is on by default.
      expect(tester.widget<Checkbox>(find.byType(Checkbox)).value, isTrue);
    });

    testWidgets('visibility toggle reveals the password', (tester) async {
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(FakeAdapter((r) => errorBody(500, 'x'))),
      );
      expect(_fields(tester)[1].obscureText, isTrue);
      await tester.tap(find.byTooltip('نمایش رمز عبور'));
      await tester.pump();
      expect(_fields(tester)[1].obscureText, isFalse);
    });

    testWidgets('success finishes the autofill context with the checkbox value', (
      tester,
    ) async {
      final adapter = FakeAdapter(
        (r) => jsonBody(200, {'tokens': tokensJson(), 'user': meJson()}),
      );
      final kv = MemoryKeyValueStore();
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(adapter, kv: kv),
      );
      await tester.enterText(find.byType(EditableText).at(0), '09121234567');
      await tester.enterText(find.byType(EditableText).at(1), 'secret-pass-1');
      await tester.tap(find.byType(Checkbox)); // uncheck
      await tester.pump();
      final calls = _recordAutofillFinish(tester);

      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();

      expect(adapter.requests.single.path, '/v1/auth/login');
      expect(calls, [false]);
      // Only the refresh token and device id are persisted; never the password.
      expect(kv.data.keys.toSet(), {
        SessionStore.refreshTokenKey,
        SessionStore.deviceIdKey,
      });
      expect(kv.data.values.any((v) => v.contains('secret-pass-1')), isFalse);
    });

    testWidgets('invalid_credentials and rate_limited are shown in Persian', (
      tester,
    ) async {
      var limited = false;
      final adapter = FakeAdapter(
        (r) => limited
            ? errorBody(429, 'rate_limited', headers: {
                'retry-after': ['60'],
              })
            : errorBody(401, 'invalid_credentials'),
      );
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(adapter),
      );
      await tester.enterText(find.byType(EditableText).at(0), '09121234567');
      await tester.enterText(find.byType(EditableText).at(1), 'wrong-password');
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
      expect(find.text('شماره یا رمز درست نیست'), findsOneWidget);
      expect(find.text('ساخت حساب با این شماره'), findsOneWidget);

      limited = true;
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
      expect(find.textContaining('۶۰ ثانیه'), findsOneWidget);
      // A rate limit says nothing about the account: no offer to create one.
      expect(find.text('ساخت حساب با این شماره'), findsNothing);
    });

    testWidgets('forgot password link stays', (tester) async {
      await pumpApp(
        tester,
        overrides: fakeBackendOverrides(
          FakeAdapter((r) => errorBody(500, 'x')),
        ),
      );
      expect(find.text('فراموشی رمز عبور'), findsOneWidget);
    });

    testWidgets('lockout and network errors use the usual texts', (
      tester,
    ) async {
      var network = false;
      final adapter = FakeAdapter(
        (r) => network
            ? errorBody(503, 'unavailable')
            : errorBody(429, 'rate_limited'),
      );
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(adapter),
      );
      await tester.enterText(find.byType(EditableText).at(0), '09121234567');
      await tester.enterText(find.byType(EditableText).at(1), 'some-password');
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
      expect(find.textContaining('تلاش‌های زیاد'), findsOneWidget);
      network = true;
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
      expect(find.text('ساخت حساب با این شماره'), findsNothing);
      expect(find.text('شماره یا رمز درست نیست'), findsNothing);
    });
  });

  group('creating an account on the same page', () {
    /// Login answers 401; the rest as given.
    FakeAdapter backend({
      ResponseBody Function(RecordedRequest)? signup,
    }) => FakeAdapter((r) {
      if (r.path == '/v1/auth/login') return errorBody(401, 'invalid_credentials');
      if (r.path == '/v1/auth/signup') {
        return (signup ?? (_) => errorBody(500, 'x'))(r);
      }
      return errorBody(500, 'unexpected ${r.path}');
    });

    Future<void> failLogin(WidgetTester tester) async {
      await tester.enterText(find.byType(EditableText).at(0), '09121234567');
      await tester.enterText(find.byType(EditableText).at(1), 'password-one');
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
    }

    testWidgets('the card grows a name and a confirmation field', (
      tester,
    ) async {
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(backend()),
      );
      // Nothing to create before a login has failed.
      expect(find.text('ساخت حساب با این شماره'), findsNothing);
      expect(_fields(tester), hasLength(2));
      await failLogin(tester);
      await tester.tap(find.text('ساخت حساب با این شماره'));
      await tester.pumpAndSettle();
      final fields = _fields(tester);
      expect(fields, hasLength(4)); // phone, name, password, confirmation
      expect(fields[0].controller.text, '09121234567'); // kept
      expect(fields[2].controller.text, 'password-one'); // kept
      expect(fields[2].autofillHints, [AutofillHints.newPassword]);
      expect(fields[3].autofillHints, [AutofillHints.newPassword]);
      expect(find.textContaining('بدون ایمیل تأییدشده رمز عبور قابل بازیابی نیست'),
          findsOneWidget);
      // The number is not verified: the note says so next to the email note.
      expect(find.textContaining('شماره‌ات تأیید نمی‌شود'), findsOneWidget);
    });

    testWidgets('a name and a matching confirmation are required', (
      tester,
    ) async {
      final adapter = backend();
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(adapter),
      );
      await failLogin(tester);
      await tester.tap(find.text('ساخت حساب با این شماره'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(EditableText).at(3), 'password-two');
      await tester.ensureVisible(find.text('ساخت حساب').last);
      await tester.tap(find.text('ساخت حساب').last);
      await tester.pumpAndSettle();
      expect(find.text('این فیلد الزامی است'), findsOneWidget); // the name
      expect(find.text('تکرار رمز عبور با رمز عبور یکی نیست'), findsOneWidget);
      expect(adapter.count('/v1/auth/signup'), 0);
    });

    testWidgets('success sends the same phone and password with the name', (
      tester,
    ) async {
      final adapter = backend(
        signup: (r) => jsonBody(201, {
          'tokens': tokensJson(),
          'user': meJson(email: null),
        }),
      );
      final kv = MemoryKeyValueStore();
      await pumpApp(tester, overrides: fakeBackendOverrides(adapter, kv: kv));
      await failLogin(tester);
      await tester.tap(find.text('ساخت حساب با این شماره'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(EditableText).at(1), 'Sara');
      await tester.enterText(find.byType(EditableText).at(3), 'password-one');
      final calls = _recordAutofillFinish(tester);
      await tester.ensureVisible(find.text('ساخت حساب').last);
      await tester.tap(find.text('ساخت حساب').last);
      await tester.pumpAndSettle();

      final body = adapter.requests
          .firstWhere((r) => r.path == '/v1/auth/signup')
          .body as Map;
      expect(body['phone'], '09121234567');
      expect(body['password'], 'password-one');
      expect(body['display_name'], 'Sara');
      // Saved only after the real success.
      expect(calls.first, true);
      expect(kv.data.values.any((v) => v.contains('password-one')), isFalse);
      // No email gate: signed in without an email, straight into the app.
      expect(find.text('دورهمی‌ها'), findsWidgets);
      expect(find.text('ارسال کد تأیید'), findsNothing);
    });

    testWidgets('a taken number says so, offers recovery and collapses', (
      tester,
    ) async {
      final adapter = backend(
        signup: (r) => errorBody(409, 'phone_unavailable'),
      );
      final kv = MemoryKeyValueStore();
      await pumpApp(tester, overrides: fakeBackendOverrides(adapter, kv: kv));
      await failLogin(tester);
      await tester.tap(find.text('ساخت حساب با این شماره'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(EditableText).at(1), 'Sara');
      await tester.enterText(find.byType(EditableText).at(3), 'password-one');
      await tester.ensureVisible(find.text('ساخت حساب').last);
      await tester.tap(find.text('ساخت حساب').last);
      await tester.pumpAndSettle();

      // Still signed out: nothing saved and no waiting invite accepted.
      final auth = ProviderScope.containerOf(
        tester.element(find.byType(MaterialApp)),
      ).read(authControllerProvider);
      expect(auth.status, AuthStatus.signedOut);
      expect(auth.user, isNull);
      expect(kv.data.containsKey(SessionStore.refreshTokenKey), isFalse);
      expect(
        adapter.requests.where((r) => r.path.endsWith('/accept')),
        isEmpty,
      );
      expect(
        find.text(
          'این شماره قبلاً ثبت شده؛ رمز را درست وارد کن یا رمز را فراموش کرده‌ای؟',
        ),
        findsOneWidget,
      );
      expect(_fields(tester), hasLength(2)); // collapsed
      expect(_fields(tester)[0].controller.text, '09121234567');
      expect(find.text('ساخت حساب با این شماره'), findsNothing);
      // The recover link leads on.
      await tester.tap(find.text('فراموشی رمز عبور'));
      await tester.pumpAndSettle();
      expect(find.text('ارسال کد'), findsOneWidget);
    });

    testWidgets('a rate limit while creating keeps the card open', (
      tester,
    ) async {
      final adapter = backend(signup: (r) => errorBody(429, 'rate_limited'));
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(adapter),
      );
      await failLogin(tester);
      await tester.tap(find.text('ساخت حساب با این شماره'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(EditableText).at(1), 'Sara');
      await tester.enterText(find.byType(EditableText).at(3), 'password-one');
      await tester.ensureVisible(find.text('ساخت حساب').last);
      await tester.tap(find.text('ساخت حساب').last);
      await tester.pumpAndSettle();
      expect(find.textContaining('تلاش‌های زیاد'), findsOneWidget);
      expect(_fields(tester), hasLength(4));
    });
  });

  group('sign-up validation on the single page', () {
    testWidgets('a short password is rejected on the client', (tester) async {
      final adapter = FakeAdapter((r) {
        if (r.path == '/v1/auth/login') {
          return errorBody(401, 'invalid_credentials');
        }
        return errorBody(500, 'x');
      });
      await pumpScreen(
        tester,
        const LoginScreen(),
        overrides: fakeBackendOverrides(adapter),
      );
      await tester.enterText(find.byType(EditableText).at(0), '09121234567');
      await tester.enterText(find.byType(EditableText).at(1), 'password-one');
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('ساخت حساب با این شماره'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(EditableText).at(1), 'Sara');
      await tester.enterText(find.byType(EditableText).at(2), 'short');
      await tester.enterText(find.byType(EditableText).at(3), 'short');
      await tester.ensureVisible(find.text('ساخت حساب').last);
      await tester.tap(find.text('ساخت حساب').last);
      await tester.pumpAndSettle();
      expect(find.text('رمز عبور باید بین ۸ تا ۱۲۸ نویسه باشد'), findsOneWidget);
      expect(adapter.count('/v1/auth/signup'), 0);
    });
  });

  group('email step', () {
    // Signed in without a verified email; the fake backend implements the
    // two endpoints. [pending] is what GET/PUT return.
    FakeAdapter backend({bool verifyOk = true}) {
      String? pending;
      return FakeAdapter((r) {
        if (r.path == '/v1/me/email') {
          if ((r.body as Map)['current_password'] != 'my password 1') {
            return errorBody(403, 'wrong_password');
          }
          pending = (r.body as Map)['email'] as String;
          return jsonBody(202, meJson(email: null, pendingEmail: pending));
        }
        if (r.path == '/v1/me/email/verify') {
          return verifyOk
              ? jsonBody(200, meJson(email: pending))
              : errorBody(400, 'invalid_code');
        }
        if (r.path == '/v1/auth/logout') return jsonBody(204, null);
        return errorBody(500, 'unexpected');
      });
    }

    Future<void> pumpEmailStep(WidgetTester tester, FakeAdapter adapter) =>
        pumpScreen(
          tester,
          const EmailSetupScreen(),
          overrides: [
            ...fakeBackendOverrides(adapter),
            authControllerProvider.overrideWith(NeedsEmailAuthController.new),
          ],
        );

    testWidgets('the email page is an ordinary page with no log-out', (
      tester,
    ) async {
      await pumpEmailStep(tester, backend());
      expect(find.text('برای بازیابی رمز عبور، کد به این ایمیل فرستاده می‌شود'),
          findsOneWidget);
      expect(find.text('خروج'), findsNothing);
      final fields = _fields(tester);
      expect(fields, hasLength(2));
      expect(fields[0].autofillHints, [AutofillHints.email]);
      expect(fields[0].keyboardType, TextInputType.emailAddress);
      expect(fields[1].autofillHints, [AutofillHints.password]);
      expect(fields[1].obscureText, isTrue);
      expect(fields[1].enableSuggestions, isFalse);
      expect(fields[1].autocorrect, isFalse);
      expect(
        tester.widget<AutofillGroup>(find.byType(AutofillGroup)).onDisposeAction,
        AutofillContextAction.cancel,
      );
    });

    testWidgets('a missing password is rejected on the client', (tester) async {
      final adapter = backend();
      await pumpEmailStep(tester, adapter);
      await tester.enterText(find.byType(EditableText).at(0), 'a@example.org');
      await tester.tap(find.text('ارسال کد تأیید'));
      await tester.pumpAndSettle();
      expect(find.text('این فیلد الزامی است'), findsOneWidget);
      expect(adapter.requests, isEmpty);
    });

    testWidgets('a wrong password shows the wrong_password message and stays', (
      tester,
    ) async {
      final adapter = backend();
      await pumpEmailStep(tester, adapter);
      await _sendEmail(tester, 'a@example.org', password: 'not my password');
      expect(find.text('رمز عبور درست نیست'), findsOneWidget);
      expect(find.text('ارسال کد تأیید'), findsOneWidget);
    });

    testWidgets('after a restart, resend asks for the password again', (
      tester,
    ) async {
      final adapter = backend();
      await pumpScreen(
        tester,
        const EmailSetupScreen(),
        overrides: [
          ...fakeBackendOverrides(adapter),
          authControllerProvider.overrideWith(PendingEmailAuthController.new),
        ],
      );
      await tester.tap(find.text('ارسال دوباره'));
      await tester.pumpAndSettle();
      expect(adapter.requests, isEmpty);
      final fields = _fields(tester);
      expect(fields[0].controller.text, 'sara@example.org');
      expect(fields[1].controller.text, isEmpty);
    });

    testWidgets('empty email is rejected on the client', (tester) async {
      final adapter = backend();
      await pumpEmailStep(tester, adapter);
      await tester.tap(find.text('ارسال کد تأیید'));
      await tester.pumpAndSettle();
      expect(find.text('این فیلد الزامی است'), findsNWidgets(2));
      expect(adapter.requests, isEmpty);
    });

    testWidgets('code stage shows pending_email, a numeric one-time-code '
        'field and a disabled resend during the countdown', (tester) async {
      final adapter = backend();
      await pumpEmailStep(tester, adapter);
      await _sendEmail(tester, 'sara@example.org');

      expect(adapter.requests.single.method, 'PUT');
      expect(adapter.requests.single.body, {
        'email': 'sara@example.org',
        'current_password': 'my password 1',
      });
      expect(adapter.requests.single.authorization, isNull); // no token yet
      expect(find.textContaining('sara@example.org'), findsOneWidget);
      final code = _fields(tester).single;
      expect(code.autofillHints, [AutofillHints.oneTimeCode]);
      expect(code.keyboardType, TextInputType.number);

      TextButton resend() => tester.widget<TextButton>(
        find.ancestor(
          of: find.textContaining('ارسال دوباره'),
          matching: find.byType(TextButton),
        ),
      );
      expect(resend().onPressed, isNull);
      expect(find.text('ارسال دوباره (۶۰ ثانیه)'), findsOneWidget);

      await tester.pump(const Duration(seconds: 30));
      expect(resend().onPressed, isNull);
      expect(find.text('ارسال دوباره (۳۰ ثانیه)'), findsOneWidget);

      await tester.pump(const Duration(seconds: 30));
      expect(resend().onPressed, isNotNull);
      expect(find.text('ارسال دوباره'), findsOneWidget);

      // Resend sends the pending address again and restarts the countdown.
      await tester.tap(find.text('ارسال دوباره'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(adapter.count('/v1/me/email'), 2);
      expect(adapter.requests.last.body, adapter.requests.first.body);
      expect(find.text('ارسال دوباره (۶۰ ثانیه)'), findsOneWidget);
      // Leave no pending timer behind.
      await tester.pump(const Duration(seconds: 61));
    });

    testWidgets('change email goes back to stage 1', (tester) async {
      await pumpEmailStep(tester, backend());
      await _sendEmail(tester, 'a@example.org');
      await tester.tap(find.text('تغییر ایمیل'));
      await tester.pump();
      expect(find.text('ارسال کد تأیید'), findsOneWidget);
      expect(_fields(tester)[0].autofillHints, [AutofillHints.email]);
      expect(_fields(tester)[1].controller.text, isEmpty);
      await tester.pump(const Duration(seconds: 61));
    });

    testWidgets('verify success closes the page and the reminder goes', (
      tester,
    ) async {
      final adapter = backend();
      final kv = MemoryKeyValueStore();
      await pumpApp(
        tester,
        overrides: [
          ...fakeBackendOverrides(adapter, kv: kv),
          authControllerProvider.overrideWith(NeedsEmailAuthController.new),
        ],
      );
      // Signed in without an email lands on the events home, not a gate.
      expect(find.text('دورهمی‌ها'), findsWidgets);
      expect(find.text('برای بازیابی رمز یک ایمیل اضافه کن'), findsOneWidget);
      await tester.tap(find.text('افزودن'));
      await tester.pumpAndSettle();
      await _sendEmail(tester, 'sara@example.org');
      await tester.enterText(find.byType(EditableText), '۱۲۳۴۵۶');
      await tester.tap(find.text('تأیید'));
      await tester.pumpAndSettle();

      expect((adapter.requests.last.body as Map)['code'], '۱۲۳۴۵۶'); // as typed
      expect(find.text('ارسال کد تأیید'), findsNothing);
      expect(find.text('دورهمی‌ها'), findsWidgets);
      expect(find.text('برای بازیابی رمز یک ایمیل اضافه کن'), findsNothing);
      // Nothing about the email or the code is stored.
      expect(kv.data.values.any((v) => v.contains('example.org')), isFalse);
      expect(kv.data.values.any((v) => v.contains('۱۲۳۴۵۶')), isFalse);
      expect(kv.data.values.any((v) => v.contains('my password 1')), isFalse);
    });

    testWidgets('a wrong code shows the invalid_code message and stays', (
      tester,
    ) async {
      await pumpEmailStep(tester, backend(verifyOk: false));
      await _sendEmail(tester, 'sara@example.org');
      await tester.enterText(find.byType(EditableText), '000000');
      await tester.tap(find.text('تأیید'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(find.textContaining('کد واردشده درست نیست'), findsOneWidget);
      await tester.pump(const Duration(seconds: 61));
    });
  });

  group('password reset by emailed code', () {
    FakeAdapter backend({int recoverStatus = 200}) => FakeAdapter((r) {
      if (r.path == '/v1/auth/recover/request') return jsonBody(202, null);
      if (r.path == '/v1/auth/recover') {
        return recoverStatus == 200
            ? jsonBody(200, {'tokens': tokensJson(), 'user': meJson()})
            : errorBody(401, 'invalid_credentials');
      }
      return errorBody(500, 'unexpected');
    });

    Future<void> openRecoverConfirm(
      WidgetTester tester,
      FakeAdapter adapter, {
      MemoryKeyValueStore? kv,
      String phone = '09121234567',
    }) async {
      await pumpApp(tester, overrides: fakeBackendOverrides(adapter, kv: kv));
      await tester.tap(find.text('فراموشی رمز عبور'));
      await tester.pumpAndSettle();
      expect(_fields(tester).single.autofillHints, contains(AutofillHints.username));
      await tester.enterText(find.byType(EditableText), phone);
      await tester.tap(find.text('ارسال کد'));
      await tester.pumpAndSettle();
    }

    for (final phone in ['09121234567', '02112345678', '۰۹۹۹۰۰۰۰۰۰۰']) {
      testWidgets('the neutral text is shown for any number ($phone)', (
        tester,
      ) async {
        final adapter = backend();
        await openRecoverConfirm(tester, adapter, phone: phone);
        expect(adapter.requests.single.path, '/v1/auth/recover/request');
        expect(adapter.requests.single.body, {'phone': phone});
        expect(
          find.text('اگر این شماره ایمیل تأییدشده داشته باشد، کد ۶ رقمی به آن فرستاده شد'),
          findsOneWidget,
        );
        // Never claims the mail was sent.
        expect(find.textContaining('ارسال شد'), findsNothing);
      });
    }

    testWidgets('empty phone is rejected on the client', (tester) async {
      final adapter = backend();
      await pumpApp(tester, overrides: fakeBackendOverrides(adapter));
      await tester.tap(find.text('فراموشی رمز عبور'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('ارسال کد'));
      await tester.pumpAndSettle();
      expect(find.text('این فیلد الزامی است'), findsOneWidget);
      expect(adapter.requests, isEmpty);
    });

    testWidgets('autofill hints on the code and new-password fields', (
      tester,
    ) async {
      await openRecoverConfirm(tester, backend());
      final fields = _fields(tester);
      expect(fields[0].autofillHints, [AutofillHints.oneTimeCode]);
      expect(fields[0].keyboardType, TextInputType.number);
      expect(fields[1].autofillHints, [AutofillHints.newPassword]);
      expect(fields[2].autofillHints, [AutofillHints.newPassword]);
      expect(fields[1].enableSuggestions, isFalse);
      expect(fields[1].autocorrect, isFalse);
    });

    testWidgets('confirm mismatch blocks the request', (tester) async {
      final adapter = backend();
      await openRecoverConfirm(tester, adapter);
      await tester.enterText(find.byType(EditableText).at(0), '123456');
      await tester.enterText(find.byType(EditableText).at(1), 'brand-new-pass');
      await tester.enterText(find.byType(EditableText).at(2), 'another-pass-1');
      await tester.ensureVisible(find.text('تغییر رمز عبور').last);
      await tester.tap(find.text('تغییر رمز عبور').last);
      await tester.pumpAndSettle();
      expect(find.text('تکرار رمز عبور با رمز عبور یکی نیست'), findsOneWidget);
      expect(adapter.count('/v1/auth/recover'), 0);
    });

    testWidgets('success signs in, offers to update the saved password and '
        'stores nothing', (tester) async {
      final adapter = backend();
      final kv = MemoryKeyValueStore();
      await openRecoverConfirm(tester, adapter, kv: kv, phone: '۰۹۱۲۱۲۳۴۵۶۷');
      await tester.enterText(find.byType(EditableText).at(0), '۱۲۳۴۵۶');
      await tester.enterText(find.byType(EditableText).at(1), 'brand-new-pass');
      await tester.enterText(find.byType(EditableText).at(2), 'brand-new-pass');
      final calls = _recordAutofillFinish(tester);
      await tester.ensureVisible(find.text('تغییر رمز عبور').last);
      await tester.tap(find.text('تغییر رمز عبور').last);
      await tester.pumpAndSettle();

      final body = adapter.requests.last.body as Map;
      expect(body['phone'], '۰۹۱۲۱۲۳۴۵۶۷'); // as typed
      expect(body['code'], '۱۲۳۴۵۶');
      expect(body['new_password'], 'brand-new-pass');
      expect(calls.first, true);
      expect(find.text('دورهمی‌ها'), findsWidgets); // the shell
      expect(
        kv.data.values.any(
          (v) => v.contains('brand-new-pass') || v.contains('۱۲۳۴۵۶'),
        ),
        isFalse,
      );
    });

    testWidgets('a wrong code shows the credentials error', (tester) async {
      await openRecoverConfirm(tester, backend(recoverStatus: 401));
      await tester.enterText(find.byType(EditableText).at(0), '000000');
      await tester.enterText(find.byType(EditableText).at(1), 'brand-new-pass');
      await tester.enterText(find.byType(EditableText).at(2), 'brand-new-pass');
      await tester.ensureVisible(find.text('تغییر رمز عبور').last);
      await tester.tap(find.text('تغییر رمز عبور').last);
      await tester.pumpAndSettle();
      expect(find.textContaining('اطلاعات واردشده درست نیست'), findsOneWidget);
    });
  });

  group('routing and logout', () {
    test('redirects follow the auth state', () {
      const out = AuthState.signedOut();
      const unknown = AuthState.unknown();
      const offline = AuthState.signedIn(); // profile not fetched yet
      final verified = AuthState.signedIn(user: testMe);
      expect(AppRoutes.redirectFor(unknown, '/events'), AppRoutes.splash);
      expect(AppRoutes.redirectFor(out, '/events'), AppRoutes.login);
      expect(AppRoutes.redirectFor(out, '/signup'), isNull); // forwards to login
      expect(AppRoutes.redirectFor(out, '/recover/confirm'), isNull);
      expect(AppRoutes.redirectFor(offline, '/profile'), AppRoutes.profileGate);
      expect(AppRoutes.redirectFor(verified, '/login'), AppRoutes.events);
      expect(AppRoutes.redirectFor(verified, '/profile'), isNull);
    });

    test('no email gate: a user without a verified email is not held', () {
      final noEmail = AuthState.signedIn(user: Me.fromJson(meJson(email: null)));
      final pending = AuthState.signedIn(
        user: Me.fromJson(meJson(email: null, pendingEmail: 'a@example.org')),
      );
      for (final state in [noEmail, pending]) {
        expect(state.needsProfile, isFalse);
        expect(state.lacksEmail, isTrue);
        expect(AppRoutes.redirectFor(state, '/events'), isNull);
        expect(AppRoutes.redirectFor(state, '/profile'), isNull);
        expect(AppRoutes.redirectFor(state, '/profile/email'), isNull);
        // The sign-in page is left as for anyone else.
        expect(AppRoutes.redirectFor(state, '/login'), AppRoutes.events);
        expect(AppRoutes.redirectFor(state, '/signup'), AppRoutes.events);
      }
    });

    testWidgets('a stored refresh token starts signed in; logout returns to login',
        (tester) async {
      final adapter = FakeAdapter((r) {
        if (r.path == '/v1/auth/refresh') {
          return jsonBody(200, {'tokens': tokensJson()});
        }
        if (r.path == '/v1/auth/logout') return jsonBody(204, null);
        return r.authorization == null
            ? errorBody(401, 'unauthenticated')
            : jsonBody(200, meJson());
      });
      final kv = MemoryKeyValueStore({SessionStore.refreshTokenKey: 'odr1_old'});
      await pumpApp(tester, overrides: fakeBackendOverrides(adapter, kv: kv));
      expect(find.text('دورهمی‌ها'), findsWidgets);

      await tester.tap(find.text('پروفایل'));
      await tester.pumpAndSettle();
      expect(find.text('Sara'), findsOneWidget);
      // Below the fold of the test window.
      await tester.scrollUntilVisible(
        find.text('خروج از حساب'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.ensureVisible(find.text('خروج از حساب'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('خروج از حساب'));
      await tester.pumpAndSettle();

      expect(find.text('ورود به دونگینو'), findsOneWidget);
      expect(adapter.count('/v1/auth/logout'), 1);
      expect(kv.data.containsKey(SessionStore.refreshTokenKey), isFalse);
      expect(kv.data.containsKey(SessionStore.deviceIdKey), isTrue);
    });
  });
}
