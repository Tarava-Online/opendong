import 'dart:async';
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/profile/avatar_section.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';

import '../helpers/fakes.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _card = '6037991111111112';
const _iban = 'IR580540105180021273113007';
const _avatarUrl = 'https://files.example.org/avatars/a.jpg?sig=1';

const _editTile = 'ویرایش پروفایل و حساب دریافت';

/// Records the `setSecure` calls of the FLAG_SECURE channel.
List<bool> _recordSecureWindow(WidgetTester tester) {
  final calls = <bool>[];
  final messenger = tester.binding.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(SecureWindow.channel, (call) async {
    if (call.method == 'setSecure') calls.add(call.arguments as bool);
    return null;
  });
  addTearDown(
    () => messenger.setMockMethodCallHandler(SecureWindow.channel, null),
  );
  return calls;
}

Finder _field(int index) => find.byType(EditableText).at(index);

String _text(WidgetTester tester, int index) =>
    tester.widget<EditableText>(_field(index)).controller.text;

Future<void> _back(WidgetTester tester) async {
  // `pageBack` looks for the English tooltip.
  await tester.tap(find.byType(BackButton));
  await tester.pumpAndSettle();
}

void main() {
  setUpAll(loadAppFonts);

  group('edit', () {
    testWidgets('sends ASCII digits for the changed fields and saves', (
      tester,
    ) async {
      final fakes = ProfileFakes(
        (r) => jsonBody(
          200,
          meJson(name: 'Mina', paymentCard: _card, iban: _iban),
        ),
      );
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text(_editTile));
      expect(find.text('فعلاً فقط خودت این اطلاعات را می‌بینی'), findsOneWidget);

      await tester.enterText(_field(0), 'Mina');
      await tester.enterText(_field(1), '۶۰۳۷۹۹۱۱۱۱۱۱۱۱۱۲');
      await tester.enterText(_field(2), _iban.toLowerCase());
      expect(_text(tester, 1), '6037 9911 1111 1112');
      expect(_text(tester, 2), 'IR58 0540 1051 8002 1273 1130 07');
      await tapVisible(tester, find.text('ذخیره'));

      final req = fakes.calls.single;
      expect(req.method, 'PATCH');
      expect(req.body, {
        'display_name': 'Mina',
        'payment_card': _card,
        'iban': _iban,
      });
      // Back on the profile tab with the new name.
      expect(find.text('پروفایل ذخیره شد'), findsOneWidget);
      expect(find.text('ویرایش پروفایل'), findsNothing);
      expect(find.text(_editTile), findsOneWidget);
      // The list builds lazily and is a little longer (the age row): the
      // header may be scrolled out of the built range.
      await tester.scrollUntilVisible(find.text('Mina'), -200);
      expect(find.text('Mina'), findsOneWidget);
    });

    testWidgets('emptied fields are sent as null', (tester) async {
      final fakes = ProfileFakes(
        (r) => jsonBody(200, meJson()),
        me: meJson(paymentCard: _card, iban: _iban),
      );
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text(_editTile));
      expect(_text(tester, 1), '6037 9911 1111 1112');
      await tester.enterText(_field(1), '');
      await tester.enterText(_field(2), '');
      await tapVisible(tester, find.text('ذخیره'));
      expect(fakes.calls.single.body, {'payment_card': null, 'iban': null});
    });

    testWidgets('nothing changed: nothing is sent', (tester) async {
      final fakes = ProfileFakes((r) => errorBody(500, 'x'));
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text(_editTile));
      await tapVisible(tester, find.text('ذخیره'));
      expect(fakes.calls, isEmpty);
    });

    testWidgets('validation errors send nothing', (tester) async {
      final fakes = ProfileFakes((r) => errorBody(500, 'x'));
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text(_editTile));
      await tester.enterText(_field(0), '   ');
      await tester.enterText(_field(1), '6037991111111111');
      await tester.enterText(_field(2), 'IR12');
      await tapVisible(tester, find.text('ذخیره'));
      expect(find.text('این فیلد الزامی است'), findsOneWidget);
      expect(
        find.text('شماره کارت درست نیست؛ ۱۶ رقم را بررسی کن'),
        findsOneWidget,
      );
      expect(
        find.text('شماره شبا درست نیست؛ IR و ۲۴ رقم را بررسی کن'),
        findsOneWidget,
      );
      expect(fakes.calls, isEmpty);
    });

    testWidgets('a server error is shown and the screen stays', (tester) async {
      final fakes = ProfileFakes((r) => errorBody(400, 'invalid_card'));
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text(_editTile));
      await tester.enterText(_field(1), _card);
      await tapVisible(tester, find.text('ذخیره'));
      expect(find.text('سرور شماره کارت را نپذیرفت'), findsOneWidget);
      expect(find.text('ویرایش پروفایل'), findsOneWidget);
    });

    testWidgets('card fields have no autofill and no keyboard learning', (
      tester,
    ) async {
      final fakes = ProfileFakes((r) => errorBody(500, 'x'));
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text(_editTile));
      for (final index in [1, 2]) {
        final field = tester.widget<EditableText>(_field(index));
        expect(field.autofillHints, isNull);
        expect(field.enableSuggestions, isFalse);
        expect(field.autocorrect, isFalse);
        expect(field.enableIMEPersonalizedLearning, isFalse);
      }
    });

    testWidgets('FLAG_SECURE is on only while the screen is shown', (
      tester,
    ) async {
      final secure = _recordSecureWindow(tester);
      final fakes = ProfileFakes((r) => errorBody(500, 'x'));
      await openProfile(tester, fakes);
      expect(secure, isEmpty);
      await tapVisible(tester, find.text(_editTile));
      expect(secure, [true]);
      await _back(tester);
      expect(secure, [true, false]);
    });

    testWidgets('FLAG_SECURE is lifted when the session expires', (
      tester,
    ) async {
      final secure = _recordSecureWindow(tester);
      final fakes = ProfileFakes((r) => errorBody(500, 'x'));
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text(_editTile));
      unawaited(
        containerOf(tester).read(authControllerProvider.notifier).sessionExpired(),
      );
      await tester.pumpAndSettle();
      expect(find.text('ورود به دونگینو'), findsOneWidget);
      expect(secure, [true, false]);
    });
  });

  group('avatar', () {
    testWidgets('upload from the gallery, then discard the picked copy', (
      tester,
    ) async {
      final fakes = ProfileFakes(
        (r) => jsonBody(200, meJson(avatarUrl: _avatarUrl)),
      )..photo = XFile.fromData(tinyPng);
      await openProfile(tester, fakes);
      expect(find.text('حذف عکس'), findsNothing);
      await tapVisible(tester, find.text('تغییر عکس'));
      await tapVisible(tester, find.text('انتخاب از گالری'));

      // The picker's file is gone before the user has decided anything.
      expect(find.text('برش عکس'), findsOneWidget);
      expect(fakes.discarded, hasLength(1));
      expect(fakes.calls, isEmpty);
      await tapVisible(tester, find.text('تأیید'));

      expect(fakes.pickedFrom, [PhotoSource.gallery]);
      expect(fakes.cropRects, [const Rect.fromLTWH(100, 0, 200, 200)]);
      expect(fakes.calls.single.path, '/v1/me/avatar');
      expect(
        (fakes.calls.single.body! as FormData).files.single.value.length,
        fakes.cropped.length,
      );
      expect(fakes.images.single.debugDisposed, isTrue);
      expect(fakes.avatarUrls, contains(_avatarUrl));
      expect(find.text('حذف عکس'), findsOneWidget);
    });

    for (final (name, leave) in [
      ('cancel', find.text('انصراف')),
      ('back', find.byType(BackButton)),
    ]) {
      testWidgets('$name on the crop screen uploads nothing', (tester) async {
        final fakes = ProfileFakes((r) => errorBody(500, 'x'))
          ..photo = XFile.fromData(tinyPng);
        await openProfile(tester, fakes);
        await tapVisible(tester, find.text('تغییر عکس'));
        await tapVisible(tester, find.text('انتخاب از گالری'));
        await tapVisible(tester, leave);

        expect(find.text('برش عکس'), findsNothing);
        expect(fakes.calls, isEmpty);
        expect(fakes.discarded, hasLength(1));
        expect(fakes.images.single.debugDisposed, isTrue);
      });
    }

    testWidgets('leaving while the crop is encoded uploads nothing', (
      tester,
    ) async {
      final gate = Completer<void>();
      final fakes = ProfileFakes((r) => errorBody(500, 'x'))
        ..photo = XFile.fromData(tinyPng)
        ..renderGate = gate;
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('تغییر عکس'));
      await tapVisible(tester, find.text('انتخاب از گالری'));
      await tapVisible(tester, find.text('تأیید'));
      await tapVisible(tester, find.text('انصراف'));
      gate.complete();
      await tester.pumpAndSettle();

      expect(find.text('تغییر عکس'), findsOneWidget);
      expect(fakes.calls, isEmpty);
    });

    testWidgets('a drag changes the square that is encoded', (tester) async {
      final fakes = ProfileFakes((r) => jsonBody(200, meJson()))
        ..photo = XFile.fromData(tinyPng);
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('تغییر عکس'));
      await tapVisible(tester, find.text('انتخاب از گالری'));
      // Far to the right: the window ends at the left edge of the picture.
      await tester.drag(
        find.byKey(const ValueKey('avatar-crop-area')),
        const Offset(1000, 0),
      );
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('تأیید'));

      expect(fakes.cropRects, [const Rect.fromLTWH(0, 0, 200, 200)]);
    });

    testWidgets('a photo that cannot be decoded is refused', (tester) async {
      final fakes = ProfileFakes((r) => errorBody(500, 'x'))
        ..photo = XFile.fromData(tinyPng)
        ..decodeError = const ApiException(ApiErrorCode.unsupportedImage);
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('تغییر عکس'));
      await tapVisible(tester, find.text('انتخاب از گالری'));

      expect(
        find.text('این فایل پذیرفته نیست؛ عکس JPEG، PNG یا WebP انتخاب کن'),
        findsOneWidget,
      );
      expect(fakes.calls, isEmpty);
      expect(fakes.discarded, hasLength(1));
    });

    testWidgets('camera is opened only when chosen; cancel sends nothing', (
      tester,
    ) async {
      final fakes = ProfileFakes((r) => errorBody(500, 'x'));
      await openProfile(tester, fakes);
      expect(fakes.pickedFrom, isEmpty);
      await tapVisible(tester, find.text('تغییر عکس'));
      await tapVisible(tester, find.text('عکس با دوربین'));
      expect(fakes.pickedFrom, [PhotoSource.camera]);
      expect(fakes.calls, isEmpty);
    });

    testWidgets('more than 5 MiB is refused before upload', (tester) async {
      final fakes = ProfileFakes((r) => errorBody(500, 'x'))
        ..photo = XFile.fromData(Uint8List(kMaxAvatarBytes + 1));
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('تغییر عکس'));
      await tapVisible(tester, find.text('انتخاب از گالری'));
      expect(find.text('حجم عکس بیشتر از ۵ مگابایت است'), findsOneWidget);
      expect(fakes.calls, isEmpty);
      expect(fakes.discarded, hasLength(1));
    });

    for (final (status, code, message) in [
      (413, 'too_large', 'حجم عکس بیشتر از ۵ مگابایت است'),
      (
        400,
        'unsupported_image',
        'این فایل پذیرفته نیست؛ عکس JPEG، PNG یا WebP انتخاب کن',
      ),
      (415, 'x', 'این فایل پذیرفته نیست؛ عکس JPEG، PNG یا WebP انتخاب کن'),
      (422, 'x', 'سرور اطلاعات واردشده را نپذیرفت؛ فیلدها را بررسی کن'),
      (429, 'rate_limited', 'تلاش‌های زیاد؛ کمی بعد دوباره امتحان کن'),
      (
        503,
        'unavailable',
        'سرویس موقتاً در دسترس نیست؛ کمی بعد دوباره امتحان کن',
      ),
    ]) {
      testWidgets('upload answered $status shows a message', (tester) async {
        final fakes = ProfileFakes((r) => errorBody(status, code))
          ..photo = XFile.fromData(tinyPng);
        await openProfile(tester, fakes);
        await tapVisible(tester, find.text('تغییر عکس'));
        await tapVisible(tester, find.text('انتخاب از گالری'));
        await tapVisible(tester, find.text('تأیید'));
        expect(find.text(message), findsOneWidget);
        expect(fakes.discarded, hasLength(1));
      });
    }

    testWidgets('remove asks first, then deletes', (tester) async {
      final fakes = ProfileFakes(
        (r) => jsonBody(204, null),
        me: meJson(avatarUrl: _avatarUrl),
      );
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('حذف عکس'));
      await tapVisible(tester, find.text('انصراف'));
      expect(fakes.calls, isEmpty);

      await tapVisible(tester, find.text('حذف عکس'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'حذف عکس'));
      expect(fakes.calls.single.method, 'DELETE');
      expect(fakes.calls.single.path, '/v1/me/avatar');
      expect(authStateOf(tester).user!.avatarUrl, isNull);
      expect(find.text('حذف عکس'), findsNothing);
    });

    testWidgets('an expired URL re-fetches the profile once', (tester) async {
      const fresh = 'https://files.example.org/avatars/a.jpg?sig=2';
      final fakes = ProfileFakes(
        (r) => errorBody(500, 'x'),
        me: meJson(avatarUrl: _avatarUrl),
      );
      fakes.brokenUrls.add(_avatarUrl);
      // The first answer carries the expired URL, the next one a fresh URL.
      var loads = 0;
      final adapter = fakes.adapter;
      await pumpApp(tester, overrides: fakes.overrides);
      loads = adapter.count('/v1/me');
      fakes.me = meJson(avatarUrl: fresh);
      await tester.tap(find.text('پروفایل'));
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 100)),
      );
      await tester.pumpAndSettle();

      expect(adapter.count('/v1/me'), loads + 1);
      expect(authStateOf(tester).user!.avatarUrl, fresh);
      expect(fakes.avatarUrls, contains(fresh));
    });

    testWidgets('a URL that keeps failing does not loop', (tester) async {
      const second = 'https://files.example.org/avatars/a.jpg?sig=2';
      final fakes = ProfileFakes(
        (r) => errorBody(500, 'x'),
        me: meJson(avatarUrl: _avatarUrl),
      );
      fakes.brokenUrls.addAll([_avatarUrl, second]);
      await pumpApp(tester, overrides: fakes.overrides);
      final loads = fakes.adapter.count('/v1/me');
      fakes.me = meJson(avatarUrl: second);
      await tester.tap(find.text('پروفایل'));
      for (var i = 0; i < 3; i++) {
        await tester.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 100)),
        );
        await tester.pumpAndSettle();
      }
      expect(fakes.adapter.count('/v1/me'), loads + 1);
    });
  });

  group('security', () {
    Future<ProfileFakes> open(
      WidgetTester tester,
      FakeHandler handler, {
      Map<String, Object?>? me,
    }) async {
      final fakes = ProfileFakes(handler, me: me);
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('امنیت'));
      return fakes;
    }

    Future<void> fill(WidgetTester tester, String confirm) async {
      await tester.enterText(_field(0), 'old password');
      await tester.enterText(_field(1), 'new password 1');
      await tester.enterText(_field(2), confirm);
    }

    testWidgets('change password succeeds and says others were logged out', (
      tester,
    ) async {
      final fakes = await open(tester, (r) => jsonBody(204, null));
      final hints = [
        for (var i = 0; i < 3; i++)
          tester.widget<EditableText>(_field(i)).autofillHints!.single,
      ];
      expect(hints, [
        AutofillHints.password,
        AutofillHints.newPassword,
        AutofillHints.newPassword,
      ]);
      await fill(tester, 'new password 1');
      await tapVisible(tester, find.text('ثبت رمز جدید'));

      expect(fakes.calls.single.path, '/v1/me/password');
      expect(fakes.calls.single.body, {
        'current_password': 'old password',
        'new_password': 'new password 1',
      });
      expect(
        find.text('رمز عبور تغییر کرد و از دستگاه‌های دیگر خارج شدی'),
        findsOneWidget,
      );
      expect([for (var i = 0; i < 3; i++) _text(tester, i)], ['', '', '']);
      // This device stays signed in.
      expect(authStateOf(tester).status, AuthStatus.signedIn);
    });

    testWidgets('wrong current password', (tester) async {
      await open(tester, (r) => errorBody(403, 'wrong_password'));
      await fill(tester, 'new password 1');
      await tapVisible(tester, find.text('ثبت رمز جدید'));
      expect(find.text('رمز عبور درست نیست'), findsOneWidget);
    });

    testWidgets('mismatching confirmation sends nothing', (tester) async {
      final fakes = await open(tester, (r) => jsonBody(204, null));
      await fill(tester, 'new password 2');
      await tapVisible(tester, find.text('ثبت رمز جدید'));
      expect(
        find.text('تکرار رمز عبور با رمز عبور یکی نیست'),
        findsOneWidget,
      );
      expect(fakes.calls, isEmpty);
    });

    testWidgets('shows both addresses', (tester) async {
      await open(
        tester,
        (r) => errorBody(500, 'x'),
        me: meJson(pendingEmail: 'new@example.org'),
      );
      expect(find.text('sara@example.org'), findsOneWidget);
      expect(find.text('new@example.org'), findsOneWidget);
    });

    testWidgets('change email runs the email flow and returns', (tester) async {
      final fakes = await open(tester, (r) {
        return r.path == '/v1/me/email'
            ? jsonBody(202, meJson(pendingEmail: 'new@example.org'))
            : jsonBody(200, meJson(email: 'new@example.org'));
      });
      await tapVisible(tester, find.text('تغییر ایمیل'));
      // Can be left, unlike the mandatory step.
      expect(find.byType(BackButton), findsOneWidget);
      expect(find.text('خروج'), findsNothing);
      await tester.enterText(_field(0), 'new@example.org');
      await tester.enterText(_field(1), 'old password');
      await tester.ensureVisible(find.text('ارسال کد تأیید'));
      await tester.tap(find.text('ارسال کد تأیید'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(fakes.calls.single.body, {
        'email': 'new@example.org',
        'current_password': 'old password',
      });
      await tester.enterText(_field(0), '123456');
      await tapVisible(tester, find.text('تأیید'));

      expect(fakes.calls.last.path, '/v1/me/email/verify');
      // Back on the security screen with the new address.
      expect(find.text('ثبت رمز جدید'), findsOneWidget);
      expect(find.text('new@example.org'), findsOneWidget);
    });
  });

  group('sessions', () {
    List<Map<String, Object?>> two() => [
      sessionJson(id: 'a', name: 'Pixel Test', current: true),
      sessionJson(id: 'b', name: 'Old Tablet'),
    ];

    Future<ProfileFakes> open(WidgetTester tester, FakeHandler handler) async {
      final fakes = ProfileFakes(handler);
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('دستگاه‌های فعال'));
      return fakes;
    }

    testWidgets('lists devices; the current one has only logout', (
      tester,
    ) async {
      await open(tester, (r) => jsonBody(200, two()));
      expect(find.text('Pixel Test'), findsOneWidget);
      expect(find.text('Old Tablet'), findsOneWidget);
      expect(find.text('این دستگاه'), findsOneWidget);
      expect(find.text('اندروید'), findsNWidgets(2));
      expect(find.textContaining('آخرین فعالیت'), findsNWidgets(2));
      expect(find.text('خروج این دستگاه'), findsOneWidget);
      expect(find.text('خروج از حساب'), findsOneWidget);
    });

    testWidgets('revoke one after confirmation', (tester) async {
      var revoked = false;
      final fakes = await open(tester, (r) {
        if (r.method == 'DELETE') {
          revoked = true;
          return jsonBody(204, null);
        }
        return jsonBody(200, revoked ? [two().first] : two());
      });
      await tapVisible(tester, find.text('خروج این دستگاه'));
      await tapVisible(tester, find.text('انصراف'));
      expect(revoked, isFalse);

      await tapVisible(tester, find.text('خروج این دستگاه'));
      await tapVisible(tester, find.text('تأیید'));
      expect(
        fakes.calls.map((r) => '${r.method} ${r.path}'),
        contains('DELETE /v1/me/sessions/b'),
      );
      expect(find.text('Old Tablet'), findsNothing);
      expect(find.text('خروج از همه دستگاه‌های دیگر'), findsNothing);
    });

    testWidgets('a session that is already gone reloads the list', (
      tester,
    ) async {
      var gone = false;
      await open(tester, (r) {
        if (r.method == 'DELETE') {
          gone = true;
          return errorBody(404, 'not_found');
        }
        return jsonBody(200, gone ? [two().first] : two());
      });
      await tapVisible(tester, find.text('خروج این دستگاه'));
      await tapVisible(tester, find.text('تأیید'));
      expect(find.text('این مورد دیگر وجود ندارد'), findsOneWidget);
      expect(find.text('Old Tablet'), findsNothing);
    });

    testWidgets('revoke all others', (tester) async {
      var revoked = false;
      final fakes = await open(tester, (r) {
        if (r.path == '/v1/me/sessions/revoke-others') {
          revoked = true;
          return jsonBody(204, null);
        }
        return jsonBody(200, revoked ? [two().first] : two());
      });
      await tapVisible(tester, find.text('خروج از همه دستگاه‌های دیگر'));
      await tapVisible(tester, find.text('تأیید'));
      expect(fakes.adapter.count('/v1/me/sessions/revoke-others'), 1);
      expect(find.text('Old Tablet'), findsNothing);
    });

    testWidgets('logout on the current device', (tester) async {
      final fakes = await open(
        tester,
        (r) => r.path == '/v1/auth/logout'
            ? jsonBody(204, null)
            : jsonBody(200, two()),
      );
      await tapVisible(tester, find.text('خروج از حساب'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'خروج از حساب'));
      expect(fakes.adapter.count('/v1/auth/logout'), 1);
      expect(fakes.kv.data[SessionStore.refreshTokenKey], isNull);
      expect(find.text('ورود به دونگینو'), findsOneWidget);
    });

    testWidgets('load failure can be retried', (tester) async {
      var fail = true;
      await open(
        tester,
        (r) => fail ? errorBody(503, 'unavailable') : jsonBody(200, two()),
      );
      fail = false;
      await tapVisible(tester, find.text('تلاش دوباره'));
      expect(find.text('Old Tablet'), findsOneWidget);
    });
  });

  group('export', () {
    final document = {'format_version': 1, 'user': <String, Object?>{}};

    testWidgets('hands the document to the save screen', (tester) async {
      final fakes = ProfileFakes((r) => jsonBody(200, document));
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('دریافت داده‌های من'));
      final (name, bytes) = fakes.saved.single;
      expect(name, matches(r'^dongino-export-\d{4}-\d{2}-\d{2}\.json$'));
      expect(jsonDecode(utf8.decode(bytes)), document);
      expect(find.text('فایل داده‌ها ذخیره شد'), findsOneWidget);
    });

    testWidgets('cancelling the save screen says nothing', (tester) async {
      final fakes = ProfileFakes((r) => jsonBody(200, document))
        ..saveResult = false;
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('دریافت داده‌های من'));
      expect(fakes.saved, hasLength(1));
      expect(find.byType(SnackBar), findsNothing);
    });

    testWidgets('rate limit is shown and nothing is saved', (tester) async {
      final fakes = ProfileFakes(
        (r) => errorBody(429, 'rate_limited', headers: {
          'retry-after': ['60'],
        }),
      );
      await openProfile(tester, fakes);
      await tapVisible(tester, find.text('دریافت داده‌های من'));
      expect(fakes.saved, isEmpty);
      expect(find.byType(SnackBar), findsOneWidget);
    });
  });

  group('delete account', () {
    Future<ProfileFakes> open(WidgetTester tester, FakeHandler handler) async {
      final fakes = ProfileFakes(handler);
      await openProfile(tester, fakes);
      // Last entry of a lazily built list: scroll until it exists.
      await tester.scrollUntilVisible(
        find.text('حذف حساب'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await tapVisible(tester, find.text('حذف حساب'));
      return fakes;
    }

    Future<void> submit(WidgetTester tester, {String word = 'حذف'}) async {
      await tester.enterText(_field(0), 'my password 1');
      await tester.enterText(_field(1), word);
      await tapVisible(tester, find.text('حذف همیشگی حساب'));
    }

    testWidgets('needs the typed word', (tester) async {
      final fakes = await open(tester, (r) => jsonBody(204, null));
      await submit(tester, word: 'نه');
      expect(find.text('کلمه تأیید درست نیست'), findsOneWidget);
      expect(fakes.calls, isEmpty);
    });

    testWidgets('success clears the session and shows login', (tester) async {
      final secure = _recordSecureWindow(tester);
      final fakes = await open(tester, (r) => jsonBody(204, null));
      expect(secure, [true]);
      await submit(tester);

      expect(fakes.calls.single.path, '/v1/me/delete');
      expect(fakes.calls.single.body, {'password': 'my password 1'});
      // No logout call: the server already revoked the session.
      expect(fakes.adapter.count('/v1/auth/logout'), 0);
      expect(fakes.kv.data.keys, isNot(contains('refresh_token')));
      expect(authStateOf(tester).status, AuthStatus.signedOut);
      expect(find.text('ورود به دونگینو'), findsOneWidget);
      expect(secure, [true, false]);
    });

    testWidgets('wrong password keeps the account', (tester) async {
      final fakes = await open(
        tester,
        (r) => errorBody(403, 'wrong_password'),
      );
      await submit(tester);
      expect(find.text('رمز عبور درست نیست'), findsOneWidget);
      expect(fakes.kv.data[SessionStore.refreshTokenKey], 'odr1_stored');
    });

    testWidgets('balance_not_zero needs a second confirmation', (tester) async {
      final fakes = await open(tester, (r) {
        final body = r.body! as Map;
        return body['confirm_balance'] == true
            ? jsonBody(204, null)
            : errorBody(409, 'balance_not_zero');
      });
      await submit(tester);
      expect(find.text('حساب تو صفر نیست'), findsOneWidget);
      await tapVisible(tester, find.text('انصراف'));
      expect(fakes.calls, hasLength(1));
      expect(authStateOf(tester).status, AuthStatus.signedIn);

      await tapVisible(tester, find.text('حذف همیشگی حساب'));
      await tapVisible(tester, find.text('با این حال حذف شود'));
      expect(fakes.calls.last.body, {
        'password': 'my password 1',
        'confirm_balance': true,
      });
      expect(find.text('ورود به دونگینو'), findsOneWidget);
    });
  });

  testWidgets('nothing but the session secrets reaches storage or the log', (
    tester,
  ) async {
    final logged = <String>[];
    final original = debugPrint;
    debugPrint = (message, {wrapWidth}) => logged.add(message ?? '');
    final fakes = ProfileFakes(
      (r) => switch (r.path) {
        '/v1/me/export' => jsonBody(200, {'user': {'iban': _iban}}),
        '/v1/me/password' => jsonBody(204, null),
        _ => jsonBody(200, meJson(paymentCard: _card, iban: _iban)),
      },
    );
    await openProfile(tester, fakes);
    await tapVisible(tester, find.text(_editTile));
    await tester.enterText(_field(1), _card);
    await tester.enterText(_field(2), _iban);
    await tapVisible(tester, find.text('ذخیره'));
    await tapVisible(tester, find.text('دریافت داده‌های من'));
    await tapVisible(tester, find.text('امنیت'));
    await tester.enterText(_field(0), 'old password');
    await tester.enterText(_field(1), 'new password 1');
    await tester.enterText(_field(2), 'new password 1');
    await tapVisible(tester, find.text('ثبت رمز جدید'));
    debugPrint = original;

    expect(fakes.saved, hasLength(1));
    expect(
      fakes.kv.data.keys,
      everyElement(
        anyOf(SessionStore.refreshTokenKey, SessionStore.deviceIdKey),
      ),
    );
    final stored = fakes.kv.data.values.join(' ');
    for (final secret in [_card, _iban, 'password', 'sara@example.org']) {
      expect(stored, isNot(contains(secret)));
      expect(logged.join(' '), isNot(contains(secret)));
    }
  });
}
