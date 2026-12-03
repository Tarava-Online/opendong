import 'package:dio/dio.dart';
import 'package:dongino/api/ledger_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/expenses/receipt_services.dart';
import 'package:dongino/features/expenses/receipt_widgets.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:dongino/features/settlement/settlement_screen.dart';
import 'package:dongino/features/settlement/transfer_receipt.dart';
import 'package:dongino/ledger/ledger_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';

import '../helpers/expenses.dart' show RecordingSecureWindow;
import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/ledger.dart';
import '../helpers/profile.dart' show tinyPng;
import '../helpers/test_app.dart';

const _attach = 'پیوست عکس رسید';
const _view = 'دیدن رسید';
const _remove = 'حذف رسید';
const _list = 'پرداخت‌ها و سپرده‌ها';
const _gallery = 'انتخاب از گالری';
const _path = '/v1/groups/g1/transfers';

/// A fake ledger with one transfer, t1, of the caller (Ali, p1).
class _Server {
  _Server({this.status = 'pending', this.isSide = true});

  final String status;

  /// False: the caller reads the transfer but is no side of it, so the server
  /// names no photo and offers nothing.
  final bool isSide;
  String? receiptId;
  bool exists = true;
  String? nextCursor;
  bool listFails = false;

  /// What the upload answers instead of 201; null means it succeeds.
  ResponseBody? uploadAnswer;
  bool uploadLost = false;
  String url = 'https://files.test/r1';

  final log = <RecordedRequest>[];
  final picked = <PhotoSource>[];
  final discarded = <XFile>[];
  final imageUrls = <String>[];

  Map<String, Object?> get transfer => transferJson(
    status: status,
    canCancel: status == 'pending',
    receiptId: receiptId,
    canAddReceipt: isSide && receiptId == null,
    canRemoveReceipt: isSide && receiptId != null && status == 'pending',
  );

  ResponseBody handle(RecordedRequest r) {
    log.add(r);
    if (r.method == 'POST' && r.path == _path) {
      exists = true;
      return jsonBody(201, transfer);
    }
    if (r.method == 'POST' && r.path == '$_path/t1/receipt') {
      if (uploadLost) {
        // It landed, the answer did not.
        receiptId = 'r1';
        throw DioException.connectionError(
          requestOptions: RequestOptions(path: r.path),
          reason: 'offline',
        );
      }
      final answer = uploadAnswer;
      if (answer != null) return answer;
      receiptId = 'r1';
      return jsonBody(201, transfer);
    }
    if (r.method == 'DELETE' && r.path == '$_path/t1/receipt/r1') {
      receiptId = null;
      return jsonBody(200, transfer);
    }
    if (r.path == _path) {
      if (listFails) return errorBody(503, 'unavailable');
      final cursor = r.uri.queryParameters['cursor'];
      if (cursor != null) {
        return jsonBody(200, [
          transferJson(id: 't2', status: status, canAddReceipt: true),
        ]);
      }
      final wanted = r.uri.queryParameters['status'] ?? status;
      return jsonBody(
        200,
        [if (exists && wanted == status) transfer],
        headers: {
          if (nextCursor case final next?) 'next-cursor': [next],
        },
      );
    }
    return switch (r.path) {
      '$_path/t1/receipt' when receiptId != null => jsonBody(200, {
        'id': receiptId,
        'url': url,
        'width': 1,
        'height': 1,
        'byte_size': 1,
        'uploaded_by_person_id': 'p1',
        'created_at': '2026-12-02T10:00:00Z',
      }),
      '$_path/t1/receipt' => errorBody(404, 'not_found'),
      '/v1/groups/g1/people' => jsonBody(200, twoHouseholds()),
      '/v1/groups/g1/ledger/me' => jsonBody(200, myBalanceJson()),
      '/v1/groups/g1/settlement' => jsonBody(200, mySettlementJson()),
      '/v1/groups/g1/fund' => jsonBody(200, fundJson()),
      '/v1/groups/g1/debts' => jsonBody(200, <Object>[]),
      '/v1/groups/g1/ledger/me/entries' => jsonBody(200, <Object>[]),
      _ => errorBody(500, 'unexpected ${r.method} ${r.path}'),
    };
  }

  List<RecordedRequest> writes(String method) => [
    for (final r in log)
      if (r.method == method) r,
  ];
}

Future<_Server> _open(
  WidgetTester tester,
  _Server server, {
  XFile? photo,
  RecordingSecureWindow? secure,
}) async {
  final overrides = <Override>[
    ...fakeBackendOverrides(FakeAdapter(server.handle)),
    authControllerProvider.overrideWith(SignedInAuthController.new),
    newLedgerIdProvider.overrideWithValue(() => 't1'),
    secureWindowProvider.overrideWithValue(secure ?? RecordingSecureWindow()),
    pickPhotoProvider.overrideWithValue((source) async {
      server.picked.add(source);
      return photo ?? XFile('picked.jpg');
    }),
    prepareReceiptProvider.overrideWithValue((_) async => tinyPng),
    discardReceiptFilesProvider.overrideWithValue(
      (file) async => server.discarded.add(file),
    ),
    receiptImageProvider.overrideWithValue((url) {
      server.imageUrls.add(url);
      return MemoryImage(tinyPng);
    }),
  ];
  await pumpScreen(tester, const SettlementScreen(), overrides: overrides);
  tester.view.physicalSize = const Size(1080, 7200);
  await tester.pumpAndSettle();
  return server;
}

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pumpAndSettle();
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

Future<void> _pickFromGallery(WidgetTester tester) async {
  await _tap(tester, find.text(_attach).last);
  await _tap(tester, find.text(_gallery));
}

void main() {
  setUpAll(loadAppFonts);

  test('a transfer from an older server has no receipt and offers none', () {
    final json = transferJson()
      ..remove('receipt_id')
      ..remove('can_add_receipt')
      ..remove('can_remove_receipt');

    final transfer = Transfer.fromJson(json);

    expect(transfer.receiptId, isNull);
    expect(transfer.canAddReceipt, isFalse);
    expect(transfer.canRemoveReceipt, isFalse);
  });

  testWidgets('a row of someone who is no side has no photo actions', (
    tester,
  ) async {
    await _open(tester, _Server(isSide: false));

    expect(find.byType(TransferReceiptButtons), findsOneWidget);
    for (final label in [_attach, _view, _remove]) {
      expect(find.text(label), findsNothing);
    }
  });

  testWidgets('a pending row takes a photo, shows it and removes it', (
    tester,
  ) async {
    final server = await _open(tester, _Server());

    await _pickFromGallery(tester);

    expect(server.picked, [PhotoSource.gallery]);
    expect(server.discarded, hasLength(1));
    final sent = server.writes('POST').single;
    expect(sent.path, '$_path/t1/receipt');
    final file = (sent.body! as FormData).files.single;
    expect(file.key, 'file');
    expect(file.value.filename, 'receipt');
    expect(find.text('عکس رسید پیوست شد'), findsOneWidget);
    expect(find.text(_attach), findsNothing);

    await _tap(tester, find.text(_view));

    expect(find.byType(ReceiptViewerScreen), findsOneWidget);
    expect(server.imageUrls, ['https://files.test/r1']);
    await _tap(tester, find.byType(CloseButton));

    await _tap(tester, find.text(_remove));
    // The dialog's button has the same words.
    await _tap(tester, find.widgetWithText(FilledButton, _remove));

    expect(server.writes('DELETE').single.path, '$_path/t1/receipt/r1');
    expect(find.text(_view), findsNothing);
    expect(find.text(_attach), findsOneWidget);
  });

  testWidgets('a photo removed elsewhere is said and the row reads again', (
    tester,
  ) async {
    final server = await _open(tester, _Server()..receiptId = 'r1');
    server.receiptId = null;

    await _tap(tester, find.text(_view));

    expect(find.byType(ReceiptViewerScreen), findsNothing);
    expect(find.text(_view), findsNothing);
    expect(find.text(_attach), findsOneWidget);
  });

  testWidgets('a refused upload says why in words of a transfer', (
    tester,
  ) async {
    final server = _Server()..uploadAnswer = errorBody(409, 'limit_reached');
    await _open(tester, server);

    await _pickFromGallery(tester);

    expect(find.text('این مورد از قبل عکس رسید دارد'), findsOneWidget);
  });

  testWidgets('a confirmed transfer is in the list; adding asks first', (
    tester,
  ) async {
    final server = await _open(tester, _Server(status: 'confirmed'));
    // Not on the money tab itself.
    expect(find.text(_attach), findsNothing);

    await _tap(tester, find.text(_list));
    await _pickFromGallery(tester);

    expect(find.textContaining('حذف یا عوض کرد'), findsOneWidget);
    expect(server.writes('POST'), isEmpty);
    await _tap(tester, find.widgetWithText(FilledButton, _attach));

    expect(server.writes('POST'), hasLength(1));
    expect(find.text(_view), findsOneWidget);
    // A decided transfer keeps it.
    expect(find.text(_remove), findsNothing);
  });

  testWidgets('the list loads older rows and survives a failed refresh', (
    tester,
  ) async {
    final server = _Server(status: 'confirmed')..nextCursor = 'c2';
    final secure = RecordingSecureWindow();
    await _open(tester, server, secure: secure);
    expect(secure.holders, 0);
    await _tap(tester, find.text(_list));
    expect(secure.holders, 1);

    await _tap(tester, find.text('نمایش بیشتر'));

    expect(
      server.log.where((r) => r.uri.queryParameters['cursor'] == 'c2'),
      hasLength(1),
    );
    expect(find.text(_attach), findsNWidgets(2));
    expect(find.text('نمایش بیشتر'), findsNothing);

    server.listFails = true;
    await tester.fling(find.byType(ListView).last, const Offset(0, 600), 1000);
    await tester.pumpAndSettle();

    expect(find.text('تلاش دوباره'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('saying no to that question uploads nothing', (tester) async {
    final server = await _open(tester, _Server(status: 'confirmed'));

    await _tap(tester, find.text(_list));
    await _pickFromGallery(tester);
    await _tap(tester, find.text('انصراف'));

    expect(server.writes('POST'), isEmpty);
    expect(find.text(_attach), findsOneWidget);
  });

  testWidgets('the payment sheet records first, then uploads the photo', (
    tester,
  ) async {
    final server = _Server()..exists = false;
    final secure = RecordingSecureWindow();
    await _open(tester, server, secure: secure);

    await _tap(tester, find.widgetWithText(FilledButton, 'ثبت پرداخت'));
    expect(find.textContaining('فقط دو طرف'), findsOneWidget);
    await _pickFromGallery(tester);
    expect(find.byType(ReceiptThumb), findsOneWidget);
    expect(server.writes('POST'), isEmpty);
    await _tap(tester, find.widgetWithText(FilledButton, 'ثبت'));

    expect(
      [for (final r in server.writes('POST')) r.path],
      [_path, '$_path/t1/receipt'],
    );
    expect(find.text('ثبت شد'), findsOneWidget);
    expect(find.byType(ReceiptThumb), findsNothing);
    expect(find.text(_view), findsOneWidget);
  });

  testWidgets('a photo taken back is not uploaded', (tester) async {
    final server = _Server()..exists = false;
    await _open(tester, server);

    await _tap(tester, find.widgetWithText(FilledButton, 'ثبت پرداخت'));
    await _pickFromGallery(tester);
    await _tap(tester, find.byTooltip('حذف رسید'));
    await _tap(tester, find.widgetWithText(FilledButton, 'ثبت'));

    expect([for (final r in server.writes('POST')) r.path], [_path]);
  });

  testWidgets(
    'a lost upload answer is not retried: the payment stays recorded',
    (tester) async {
      final server = _Server()
        ..exists = false
        ..uploadLost = true;
      await _open(tester, server);

      await _tap(tester, find.widgetWithText(FilledButton, 'ثبت پرداخت'));
      await _pickFromGallery(tester);
      await _tap(tester, find.widgetWithText(FilledButton, 'ثبت'));

      expect(server.writes('POST'), hasLength(2));
      expect(find.textContaining('شاید عکس پیوست نشده'), findsOneWidget);
      // The sheet closed, and the list shows what is really there.
      expect(find.widgetWithText(FilledButton, 'ثبت'), findsNothing);
      expect(find.text(_view), findsOneWidget);
    },
  );
}
