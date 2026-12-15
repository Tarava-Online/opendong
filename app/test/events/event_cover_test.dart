import 'package:dio/dio.dart';
import 'package:dongino/core/formatting.dart';
import 'package:dongino/expenses/receipt_services.dart';
import 'package:dongino/features/events/cover_widgets.dart';
import 'package:dongino/features/events/event_services.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:dongino/theme/skin_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';

import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/ledger.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _base = '/v1/groups/g1/events';
const _fund = '/v1/groups/g1/fund';
const _coverUrl = 'https://store.example.org/cover-1';
const _menu = 'گزینه‌های دورهمی';

class _Server {
  _Server({required this.event, this.handler, this.custodian});

  Map<String, Object?> event;
  final FakeResponse? handler;

  /// The fund's custodian.
  final String? custodian;

  final discarded = <XFile>[];
  final coverUrls = <String>[];
  bool broken = false;

  late final fakes = GroupsFakes((r) {
    final answer = handler?.call(r);
    if (answer != null) return answer;
    if (r.method != 'GET') return null;
    if (r.path == _fund) {
      return jsonBody(200, {
        'custodian_person_id': custodian,
        'custodian_account': null,
        'my_deposit': 0,
        'offered_person_id': null,
        'overview': null,
      });
    }
    if (r.path.endsWith('/expenses')) {
      return jsonBody(200, {
        'total': 0,
        'expense_count': 0,
        'can_add': true,
        'expenses': <Object>[],
      });
    }
    if (r.path.endsWith('/dong')) return jsonBody(200, eventDongJson());
    if (r.path == _base) return jsonBody(200, [event]);
    if (r.path.startsWith('$_base/')) return jsonBody(200, event);
    return null;
  });

  /// The day the skin follows; far from Yalda when null.
  DateTime? now;

  Future<void> open(WidgetTester tester) => pumpApp(
    tester,
    now: now,
    overrides: [
      ...fakes.overrides,
      yaldaCoverProvider.overrideWithValue(() async => tinyPng),
      todayProvider.overrideWithValue(() => DateTime.utc(2026, 11, 25)),
      pickPhotoProvider.overrideWithValue((_) async => XFile('photo.jpg')),
      prepareReceiptProvider.overrideWithValue((_) async => tinyPng),
      discardReceiptFilesProvider.overrideWithValue(
        (photo) async => discarded.add(photo),
      ),
      coverImageProvider.overrideWithValue((url) {
        coverUrls.add(url);
        return MemoryImage(broken ? tinyPng.sublist(0, 1) : tinyPng);
      }),
    ],
  );

  Future<void> openEvent(WidgetTester tester) async {
    await open(tester);
    await tapVisible(tester, find.byKey(const Key('event-e1')));
  }

  Future<void> openMenu(WidgetTester tester) async {
    await openEvent(tester);
    await tester.tap(find.byTooltip(_menu));
    await tester.pumpAndSettle();
  }

  Future<void> openEdit(WidgetTester tester) async {
    await openMenu(tester);
    await tester.tap(find.text('ویرایش مشخصات'));
    await tester.pumpAndSettle();
  }

  List<RecordedRequest> get writes => fakes.writes;
}

Future<void> _pickCover(WidgetTester tester) async {
  await tapVisible(tester, find.byKey(const Key('pick-cover')));
  await tester.tap(find.text('انتخاب از گالری'));
  await tester.pumpAndSettle();
}

/// Fills the new event form, with a cover, and saves it.
Future<void> _createWithCover(WidgetTester tester, _Server server) async {
  await server.open(tester);
  await tester.tap(find.text('دورهمی جدید'));
  await tester.pumpAndSettle();
  await tester.enterText(fieldLabelled('نام دورهمی'), 'لواسان');
  await tapVisible(tester, find.byKey(const Key('start-date')));
  await tapVisible(tester, find.byKey(const Key('day-1405-9-10')));
  await tapVisible(tester, find.text('تأیید'));
  await _pickCover(tester);
  expect(find.byKey(const Key('cover-preview')), findsOneWidget);
  // Nothing is uploaded before the event exists.
  expect(server.writes, isEmpty);
  await tapVisible(tester, find.text('ساخت پیش‌نویس'));
}

_Server _creating({required int coverStatus}) => _Server(
  event: eventJson(status: 'draft'),
  handler: (r) {
    if (r.method == 'POST' && r.path == _base) {
      return jsonBody(201, eventJson(status: 'draft'));
    }
    if (r.method == 'PUT' && r.path == '$_base/e1/cover') {
      return coverStatus == 200
          ? jsonBody(200, eventJson(status: 'draft'))
          : errorBody(coverStatus, 'unavailable');
    }
    return null;
  },
);

void main() {
  setUpAll(loadAppFonts);

  group('form', () {
    testWidgets('uploads the cover after the event is created', (
      tester,
    ) async {
      final server = _creating(coverStatus: 200);
      await _createWithCover(tester, server);

      expect([for (final r in server.writes) '${r.method} ${r.path}'], [
        'POST $_base',
        'PUT $_base/e1/cover',
      ]);
      final form = server.writes.last.body! as FormData;
      expect(form.files.single.key, 'file');
      expect(server.discarded, hasLength(1));
      expect(find.textContaining('تصویر کاور بارگذاری نشد'), findsNothing);
    });

    Future<void> openNew(WidgetTester tester, _Server server) async {
      await server.open(tester);
      await tester.tap(find.text('دورهمی جدید'));
      await tester.pumpAndSettle();
    }

    testWidgets('a skin with a cover offers it, and it can be removed', (
      tester,
    ) async {
      final server = _creating(coverStatus: 200)..now = DateTime(2026, 12, 20);
      await openNew(tester, server);
      expect(find.byKey(const Key('cover-preview')), findsOneWidget);
      await tapVisible(tester, find.byKey(const Key('remove-cover')));
      expect(find.byKey(const Key('cover-preview')), findsNothing);
    });

    testWidgets('the classic skin offers no cover', (tester) async {
      await openNew(tester, _creating(coverStatus: 200));
      expect(find.byKey(const Key('cover-preview')), findsNothing);
    });

    testWidgets('a failed upload keeps the event and says so', (tester) async {
      final server = _creating(coverStatus: 503);
      await _createWithCover(tester, server);

      expect(find.textContaining('تصویر کاور بارگذاری نشد'), findsOneWidget);
      // The new draft's page, and no second create.
      expect(
        find.textContaining('فقط برگزارکننده آن را می‌بیند'),
        findsOneWidget,
      );
      expect(server.writes.where((r) => r.method == 'POST'), hasLength(1));
    });

    testWidgets('removes a stored cover on save', (tester) async {
      final server = _Server(
        event: eventJson(cover: _coverUrl),
        handler: (r) =>
            r.method == 'DELETE' ? jsonBody(200, eventJson()) : null,
      );
      await server.openEdit(tester);
      expect(find.byKey(const Key('cover-preview')), findsOneWidget);

      await tapVisible(tester, find.byKey(const Key('remove-cover')));
      expect(find.byKey(const Key('cover-preview')), findsNothing);
      expect(server.writes, isEmpty);
      await tapVisible(tester, find.text('ذخیره'));

      expect(server.writes.single.method, 'DELETE');
      expect(server.writes.single.path, '$_base/e1/cover');
    });

    testWidgets('offers no cover when it may not be changed', (tester) async {
      final event = eventJson();
      (event['capabilities']! as Map).remove('can_edit_cover');
      final server = _Server(event: event);
      await server.openEdit(tester);

      expect(find.byKey(const Key('pick-cover')), findsNothing);
    });
  });

  group('event menu', () {
    Future<void> chooseCover(WidgetTester tester) async {
      await tester.tap(find.text('تصویر کاور'));
      await tester.pumpAndSettle();
    }

    testWidgets('sets a cover on a finalized event', (tester) async {
      late final _Server server;
      server = _Server(
        event: eventJson(status: 'finalized'),
        handler: (r) {
          if (r.method != 'PUT') return null;
          server.event = eventJson(status: 'finalized', cover: _coverUrl);
          return jsonBody(200, server.event);
        },
      );
      await server.openMenu(tester);
      await chooseCover(tester);
      expect(find.text('حذف تصویر'), findsNothing);
      await tester.tap(find.text('انتخاب از گالری'));
      await tester.pumpAndSettle();

      expect(server.writes.single.method, 'PUT');
      expect(server.writes.single.path, '$_base/e1/cover');
      expect(server.discarded, hasLength(1));
      // The event was fetched again.
      expect(find.byType(CoverImage), findsOneWidget);
    });

    testWidgets('removes a cover after a confirmation', (tester) async {
      late final _Server server;
      server = _Server(
        event: eventJson(status: 'finalized', cover: _coverUrl),
        handler: (r) {
          if (r.method != 'DELETE') return null;
          server.event = eventJson(status: 'finalized');
          return jsonBody(200, server.event);
        },
      );
      await server.openMenu(tester);
      await chooseCover(tester);
      await tester.tap(find.text('حذف تصویر'));
      await tester.pumpAndSettle();
      expect(server.writes, isEmpty);
      await tester.tap(find.widgetWithText(FilledButton, 'حذف تصویر'));
      await tester.pumpAndSettle();

      expect(server.writes.single.method, 'DELETE');
      expect(server.writes.single.path, '$_base/e1/cover');
      expect(find.byType(CoverImage), findsNothing);
    });

    testWidgets('says why an upload failed', (tester) async {
      final server = _Server(
        event: eventJson(status: 'finalized'),
        handler: (r) =>
            r.method == 'PUT' ? errorBody(415, 'unsupported_image') : null,
      );
      await server.openMenu(tester);
      await chooseCover(tester);
      await tester.tap(find.text('انتخاب از گالری'));
      await tester.pumpAndSettle();

      expect(find.textContaining('این فایل پذیرفته نیست'), findsOneWidget);
    });

    testWidgets('has no cover entry while the event can be edited', (
      tester,
    ) async {
      await _Server(event: eventJson()).openMenu(tester);

      expect(find.text('ویرایش مشخصات'), findsOneWidget);
      expect(find.text('تصویر کاور'), findsNothing);
    });

    testWidgets('has no cover entry on a cancelled event without one', (
      tester,
    ) async {
      await _Server(event: eventJson(status: 'cancelled')).openEvent(tester);

      expect(find.byTooltip(_menu), findsNothing);
    });

    testWidgets('only removes the cover of a cancelled event', (tester) async {
      late final _Server server;
      server = _Server(
        event: eventJson(status: 'cancelled', cover: _coverUrl),
        handler: (r) {
          if (r.method != 'DELETE') return null;
          server.event = eventJson(status: 'cancelled');
          return jsonBody(200, server.event);
        },
      );
      await server.openMenu(tester);
      expect(find.text('تصویر کاور'), findsNothing);
      await tester.tap(find.text('حذف تصویر'));
      await tester.pumpAndSettle();
      // Straight to the confirmation: no picture can be picked.
      expect(find.text('انتخاب از گالری'), findsNothing);
      expect(server.writes, isEmpty);
      await tester.tap(find.widgetWithText(FilledButton, 'حذف تصویر'));
      await tester.pumpAndSettle();

      expect(server.writes.single.method, 'DELETE');
      expect(server.writes.single.path, '$_base/e1/cover');
      expect(find.byType(CoverImage), findsNothing);
      expect(find.byTooltip(_menu), findsNothing);
    });

    testWidgets('offers no removal to someone who may not', (tester) async {
      await _Server(
        event: eventJson(status: 'cancelled', manage: false, cover: _coverUrl),
      ).openEvent(tester);

      expect(find.byTooltip(_menu), findsNothing);
    });

    testWidgets('is shown to someone who may only change the cover', (
      tester,
    ) async {
      final event = eventJson(status: 'finalized', manage: false);
      (event['capabilities']! as Map)['can_edit_cover'] = true;
      await _Server(event: event).openMenu(tester);

      expect(find.text('تصویر کاور'), findsOneWidget);
    });
  });

  group('card', () {
    testWidgets('says nothing about money once settled', (tester) async {
      final server = _Server(
        event: eventSummaryJson(status: 'settled', myNet: -150000),
      );
      await server.open(tester);

      expect(find.byKey(const Key('event-e1')), findsOneWidget);
      expect(find.textContaining('دونگ شما'), findsNothing);
    });

    testWidgets('shows the cover, faces, weight and amounts', (tester) async {
      final server = _Server(
        custodian: 'p1',
        event: eventSummaryJson(
          status: 'finalized',
          cover: _coverUrl,
          guests: 1,
          weightTotal: 2500,
          expenseTotal: 900000,
          myNet: 150000,
          preview: [
            previewJson('p1', name: 'علی'),
            previewJson('p3', avatar: 'https://store.example.org/a3'),
          ],
        ),
      );
      await server.open(tester);

      expect(find.byType(CoverImage), findsOneWidget);
      expect(server.coverUrls, contains(_coverUrl));
      expect(find.text('مادرخرج: شما'), findsOneWidget);
      // On the picture, as in the design.
      expect(
        tester.getBottomLeft(find.text('مادرخرج: شما')).dy,
        lessThan(tester.getBottomLeft(find.byType(CoverImage)).dy),
      );
      expect(find.byKey(const Key('preview-p1')), findsOneWidget);
      expect(find.byKey(const Key('preview-p3')), findsOneWidget);
      expect(find.text('۴ نفر (ضریب ۲٫۵)'), findsOneWidget);
      expect(find.text('هزینه‌ها: ${formatToman(900000)}'), findsOneWidget);
      expect(find.text('طلب شما: ${formatToman(150000)}'), findsOneWidget);
      // The badge asks for nothing of its own.
      expect(server.fakes.adapter.count(_fund), 1);
    });

    testWidgets('keeps the badge when there is no cover', (tester) async {
      final server = _Server(custodian: 'p1', event: eventSummaryJson());
      await server.open(tester);

      expect(find.byType(CoverImage), findsNothing);
      expect(find.text('مادرخرج: شما'), findsOneWidget);
    });

    testWidgets('shows what the caller owes, and no badge for others', (
      tester,
    ) async {
      final server = _Server(
        custodian: 'p2',
        event: eventSummaryJson(status: 'finalized', myNet: -150000),
      );
      await server.open(tester);

      expect(find.text('دونگ شما: ${formatToman(150000)}'), findsOneWidget);
      expect(find.text('مادرخرج: شما'), findsNothing);
      expect(find.byType(CoverImage), findsNothing);
      expect(find.textContaining('هزینه‌ها:'), findsNothing);
    });

    testWidgets('a broken cover shows no error and no address', (
      tester,
    ) async {
      final server = _Server(event: eventSummaryJson(cover: _coverUrl))
        ..broken = true;
      await server.open(tester);

      expect(find.byType(CoverImage), findsOneWidget);
      expect(find.textContaining('store.example.org'), findsNothing);
      expect(tester.takeException(), isNull);
    });
  });
}
