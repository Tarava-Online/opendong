import 'dart:async';
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/features/billing/purchase_screen.dart';
import 'package:dongino/files/file_platform.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import '../helpers/billing.dart';
import '../helpers/events.dart';
import '../helpers/fakes.dart';
import '../helpers/files.dart';
import '../helpers/groups.dart';
import '../helpers/ledger.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _base = '/v1/groups/g1/events';
const _files = '$_base/e1/files';
const _download = '$_files/f1/download';

class _Server {
  _Server({this.handler, List<Map<String, Object?>>? files})
    : files = files ?? [fileJson()];

  final FakeResponse? handler;
  List<Map<String, Object?>> files;
  bool canUpload = true;
  Object? uploadBlock;
  final transfers = FakeTransfers();

  FakeFilePlatform get phone => transfers.platform;

  late final fakes = GroupsFakes((r) {
    final answer = handler?.call(r);
    if (answer != null) return answer;
    if (r.method != 'GET') return null;
    if (r.path == '/v1/groups/g1/fund') {
      return jsonBody(200, {
        'custodian_person_id': null,
        'custodian_account': null,
        'my_deposit': 0,
        'offered_person_id': null,
        'overview': null,
      });
    }
    if (r.path == _files) {
      return jsonBody(
        200,
        fileListJson(files, canUpload: canUpload, uploadBlock: uploadBlock),
      );
    }
    if (r.path == _download) {
      return jsonBody(200, {
        'url': 'https://store.example.org/f1',
        'expires_in': 300,
        'name': 'x',
        'content_type': 'application/pdf',
        'byte_size': 2048,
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
    if (r.path == _base) return jsonBody(200, [eventJson()]);
    if (r.path.startsWith('$_base/')) return jsonBody(200, eventJson());
    return null;
  });

  /// Overrides of a build that can buy; none for the build without a store.
  List<Override> store = const [];

  Future<void> open(WidgetTester tester) async {
    await pumpApp(
      tester,
      overrides: [...fakes.overrides, ...transfers.overrides, ...store],
    );
    await tapVisible(tester, find.byKey(const Key('event-e1')));
    await tapVisible(tester, find.byKey(const Key('tab-gallery')));
  }

  int get downloads => fakes.adapter.count(_download);

  List<RecordedRequest> get uploads => [
    for (final r in fakes.writes)
      if (r.method == 'POST') r,
  ];
}

Future<void> _pickDocuments(
  WidgetTester tester,
  _Server server,
  List<String> names,
) async {
  server.phone.documents = [
    for (final name in names) PickedItem(path: '/pick/$name', name: name),
  ];
  await tester.tap(find.byKey(const Key('add-files')));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const Key('pick-documents')));
  await tester.pumpAndSettle();
}

String _sentName(RecordedRequest r) =>
    (r.body! as FormData).files.single.value.filename!;

void main() {
  setUpAll(loadAppFonts);

  group('photo location', () {
    Future<void> pick(WidgetTester tester, {required bool remove}) async {
      await tester.tap(find.byKey(const Key('add-files')));
      await tester.pumpAndSettle();
      if (remove) {
        await tester.tap(find.byKey(const Key('remove-location')));
        await tester.pumpAndSettle();
      }
      await tester.tap(find.byKey(const Key('pick-photos')));
      await tester.pumpAndSettle();
    }

    testWidgets('stays unless it is switched off', (tester) async {
      final server = _Server(files: []);
      await server.open(tester);
      server.phone.photos = const [PickedItem(path: '/p/1', name: '1.jpg')];
      await pick(tester, remove: false);

      expect(server.phone.askedLocation, isTrue);
      expect(server.phone.prepared, ['/p/1']);
      expect(server.phone.locationRemoved, isEmpty);
    });

    testWidgets('is removed before sending, also from a photo chosen as a '
        'document', (tester) async {
      final server = _Server(files: []);
      await server.open(tester);
      server.phone.photos = const [PickedItem(path: '/p/1', name: '1.jpg')];
      await pick(tester, remove: true);

      expect(server.phone.askedLocation, isFalse);
      expect(server.phone.locationRemoved, ['/p/1']);

      // The choice is kept while the screen is open.
      await _pickDocuments(tester, server, ['a.jpg']);
      expect(server.phone.locationRemoved, ['/p/1', '/pick/a.jpg']);
    });
  });

  group('list', () {
    testWidgets('shows metadata and downloads nothing', (tester) async {
      final server = _Server(
        files: [
          fileJson(),
          fileJson(
            id: 'f2',
            kind: 'photo',
            name: 'کوه.jpg',
            type: 'image/jpeg',
            sender: null,
            preview: base64Encode(tinyPng),
          ),
        ],
      );
      await server.open(tester);

      expect(find.textContaining('برنامه.pdf'), findsOneWidget);
      expect(find.textContaining('علی'), findsWidgets);
      expect(find.textContaining('عضو حذف‌شده'), findsOneWidget);
      expect(find.byKey(const Key('files-space')), findsOneWidget);
      expect(
        find.descendant(
          of: find.byKey(const Key('file-f2')),
          matching: find.byType(Image),
        ),
        findsOneWidget,
      );
      expect(find.byKey(const Key('delete-f1')), findsNothing);
      expect(server.downloads, 0);
      expect(server.transfers.fetched, isEmpty);
    });

    testWidgets('says when nothing is shared, and hides adding', (
      tester,
    ) async {
      final server = _Server(files: [])..canUpload = false;
      await server.open(tester);

      expect(find.text('هنوز فایلی به اشتراک گذاشته نشده'), findsOneWidget);
      expect(find.byKey(const Key('add-files')), findsNothing);
    });

    testWidgets('an older server gets a plain message', (tester) async {
      final server = _Server(
        handler: (r) => r.path == _files
            ? jsonBody(404, {'detail': 'Not Found'})
            : null,
      );
      await server.open(tester);

      expect(find.textContaining('به‌زودی'), findsOneWidget);
      expect(find.byKey(const Key('add-files')), findsNothing);
    });

    testWidgets('offline offers a retry', (tester) async {
      var offline = true;
      final server = _Server(
        handler: (r) {
          if (r.path == _files && offline) throw StateError('offline');
          return null;
        },
      );
      await server.open(tester);
      offline = false;
      await tapVisible(tester, find.byKey(const Key('retry-files')));

      expect(find.textContaining('برنامه.pdf'), findsOneWidget);
    });

    testWidgets('deletes after a confirmation', (tester) async {
      late final _Server server;
      server = _Server(
        files: [fileJson(canDelete: true)],
        handler: (r) {
          if (r.method != 'DELETE') return null;
          server.files = [];
          return jsonBody(204, null);
        },
      );
      await server.open(tester);
      await tapVisible(tester, find.byKey(const Key('delete-f1')));
      expect(server.fakes.writes, isEmpty);
      await tester.tap(find.widgetWithText(FilledButton, 'حذف فایل'));
      await tester.pumpAndSettle();

      expect(server.fakes.writes.single.path, '$_files/f1');
      expect(find.byKey(const Key('file-f1')), findsNothing);
    });
  });

  group('download', () {
    testWidgets('saves once, then opens the saved item', (tester) async {
      final server = _Server();
      await server.open(tester);
      await tapVisible(tester, find.byKey(const Key('file-f1')));

      expect(server.transfers.fetched, ['https://store.example.org/f1']);
      expect(server.phone.saved.single, (
        'برنامه.pdf',
        'application/pdf',
        SaveCollection.downloads,
      ));
      expect(server.phone.opened, isEmpty);

      await tapVisible(tester, find.byKey(const Key('file-f1')));
      expect(server.phone.opened, ['content://media/1']);
      expect(server.downloads, 1);
    });

    testWidgets('offers it again after it was deleted', (tester) async {
      final server = _Server();
      await server.open(tester);
      await tapVisible(tester, find.byKey(const Key('file-f1')));
      server.phone.onPhone.clear();

      await tapVisible(tester, find.byKey(const Key('file-f1')));
      expect(find.textContaining('از گوشی پاک شده'), findsOneWidget);
      expect(server.downloads, 1);

      await tapVisible(tester, find.byKey(const Key('file-f1')));
      expect(server.downloads, 2);
      expect(server.phone.saved, hasLength(2));
    });

    testWidgets('can be cancelled', (tester) async {
      final server = _Server();
      server.transfers.hold = Completer<void>();
      await server.open(tester);
      await tapVisible(tester, find.byKey(const Key('file-f1')));
      await tapVisible(tester, find.byKey(const Key('cancel-download-f1')));

      expect(server.phone.saved, isEmpty);
      expect(find.byKey(const Key('cancel-download-f1')), findsNothing);
      expect(find.text('تلاش دوباره'), findsNothing);
    });

    testWidgets('a failure can be retried', (tester) async {
      final server = _Server();
      server.transfers.failFetch = true;
      await server.open(tester);
      await tapVisible(tester, find.byKey(const Key('file-f1')));
      server.transfers.failFetch = false;
      await tapVisible(tester, find.text('تلاش دوباره'));

      expect(server.phone.saved, hasLength(1));
    });

    testWidgets('asks nothing without the storage permission', (tester) async {
      final server = _Server();
      server.phone.permission = false;
      await server.open(tester);
      await tapVisible(tester, find.byKey(const Key('file-f1')));

      expect(server.downloads, 0);
      expect(find.textContaining('دسترسی حافظه'), findsOneWidget);
    });
  });

  group('upload', () {
    testWidgets('sends one by one; a refused file does not stop the rest', (
      tester,
    ) async {
      final server = _Server(
        handler: (r) {
          if (r.method != 'POST') return null;
          return _sentName(r) == 'a.zip'
              ? errorBody(400, 'unsupported_file')
              : jsonBody(201, fileJson(id: 'f9', name: 'b.pdf'));
        },
      );
      await server.open(tester);
      await _pickDocuments(tester, server, ['a.zip', 'b.pdf']);

      expect(server.uploads, hasLength(2));
      expect(
        {for (final r in server.uploads) r.uri.queryParameters['upload_id']},
        hasLength(2),
      );
      expect(find.textContaining('این نوع فایل پذیرفته نمی‌شود'), findsOneWidget);
      expect(find.byKey(const Key('file-f9')), findsOneWidget);
      expect(server.phone.discarded, contains('/pick/b.pdf'));
    });

    testWidgets('a full quota stops the queue', (tester) async {
      final server = _Server(
        handler: (r) => r.method == 'POST'
            ? errorBody(409, 'event_storage_full')
            : null,
      );
      await server.open(tester);
      await _pickDocuments(tester, server, ['a.pdf', 'b.pdf']);

      expect(server.uploads, hasLength(1));
      expect(find.textContaining('فضای فایل این دورهمی پر است'), findsWidgets);
    });

    testWidgets('the list says uploading needs the subscription (no store)', (
      tester,
    ) async {
      final server = _Server()
        ..canUpload = false
        ..uploadBlock = 'not_paid';
      await server.open(tester);

      expect(find.byKey(const Key('files-media-not-paid')), findsOneWidget);
      expect(find.textContaining('اشتراک رسانه'), findsOneWidget);
      // No store in this build: the explanation only, no button, nothing to add.
      expect(find.byKey(const Key('files-open-purchase')), findsNothing);
      expect(find.byKey(const Key('add-files')), findsNothing);
      // Reading is never blocked.
      expect(find.byKey(const Key('file-f1')), findsOneWidget);
    });

    testWidgets('the bazaar build offers the purchase screen', (tester) async {
      final server = _Server()
        ..canUpload = false
        ..uploadBlock = 'not_paid'
        ..store = [
          billingClientProvider.overrideWithValue(FakeBillingClient()),
          billingApiProvider.overrideWithValue(FakeBillingApi()),
        ];
      await server.open(tester);

      await tapVisible(tester, find.byKey(const Key('files-open-purchase')));
      expect(find.byType(PurchaseScreen), findsOneWidget);
    });

    testWidgets('an upload refused for the subscription stops the queue', (
      tester,
    ) async {
      final server = _Server(
        handler: (r) =>
            r.method == 'POST' ? errorBody(403, 'media_not_paid') : null,
      );
      await server.open(tester);
      await _pickDocuments(tester, server, ['a.pdf', 'b.pdf']);

      // Only the first was tried; the second is stopped with it.
      expect(server.uploads, hasLength(1));
      expect(find.byKey(const Key('files-media-not-paid')), findsOneWidget);
      expect(find.byKey(const Key('files-open-purchase')), findsNothing);
      expect(find.byKey(const Key('add-files')), findsNothing);
      expect(find.textContaining('اشتراک رسانه'), findsWidgets);
    });

    testWidgets('an unknown upload_block is not a money block', (tester) async {
      final server = _Server()
        ..canUpload = true
        ..uploadBlock = 'something_new';
      await server.open(tester);

      expect(find.byKey(const Key('files-media-not-paid')), findsNothing);
      expect(find.byKey(const Key('add-files')), findsOneWidget);
    });

    testWidgets('retries a lost answer with the same upload id', (
      tester,
    ) async {
      var calls = 0;
      final server = _Server(
        handler: (r) {
          if (r.method != 'POST') return null;
          return ++calls == 1
              ? errorBody(503, 'unavailable')
              : jsonBody(200, fileJson(id: 'f9'));
        },
      );
      await server.open(tester);
      await _pickDocuments(tester, server, ['a.pdf']);

      expect(server.uploads, hasLength(2));
      expect(
        {for (final r in server.uploads) r.uri.queryParameters['upload_id']},
        hasLength(1),
      );
      expect(server.phone.prepared, hasLength(1));
      expect(find.byKey(const Key('upload-queue')), findsNothing);
    });

    testWidgets('waits as long as the server asks', (tester) async {
      var calls = 0;
      final server = _Server(
        handler: (r) {
          if (r.method != 'POST') return null;
          return ++calls == 1
              ? errorBody(
                  429,
                  'rate_limited',
                  headers: {
                    'retry-after': ['7'],
                  },
                )
              : jsonBody(201, fileJson(id: 'f9'));
        },
      );
      await server.open(tester);
      await _pickDocuments(tester, server, ['a.pdf']);

      expect(server.transfers.waits, [const Duration(seconds: 7)]);
      expect(server.uploads, hasLength(2));
    });

    testWidgets('does not send a file over 20 MB', (tester) async {
      final server = _Server();
      server.phone.sizes['/pick/big.mp3'] = 21 * 1024 * 1024;
      await server.open(tester);
      await _pickDocuments(tester, server, ['big.mp3']);

      expect(server.uploads, isEmpty);
      expect(find.textContaining('۲۰ مگابایت است'), findsOneWidget);
    });

    testWidgets('keeps the queue when the screen is left', (tester) async {
      var fail = true;
      final server = _Server(
        handler: (r) => r.method == 'POST' && fail
            ? errorBody(400, 'unsupported_file')
            : null,
      );
      await server.open(tester);
      await _pickDocuments(tester, server, ['a.zip']);
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      await tapVisible(tester, find.byKey(const Key('tab-gallery')));

      expect(find.textContaining('a.zip'), findsOneWidget);
      fail = false;
      await tapVisible(tester, find.byKey(const Key('remove-upload-a.zip')));
      expect(find.byKey(const Key('upload-queue')), findsNothing);
    });
  });
}
