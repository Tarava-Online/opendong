import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'dart:ui' show Locale;

import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:dongino/push/push_background.dart';
import 'package:dongino/push/push_message.dart';
import 'package:dongino/push/push_text.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/push.dart';

const _group = '0b9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d11';
const _object = '5c1d2e3f-1111-4222-8333-444455556666';

Map<String, Object?> _payload({
  Object? v = 1,
  Object? kind = 'transfer_pending',
  Object? groupId = _group,
  Object? id = _object,
}) => {'v': v, 'kind': kind, 'group_id': groupId, 'id': id};

Uint8List _bytes(Object? json) => utf8.encode(jsonEncode(json));

void main() {
  group('payload', () {
    test('every known kind is accepted', () {
      for (final kind in PushKind.values) {
        final notice = PushNotice.parse(_bytes(_payload(kind: kind.wire)))!;
        expect(notice.kind, kind);
        expect(notice.groupId, _group);
        expect(notice.id, _object);
        expect(PushNotice.fromPayload(notice.toPayload())!.kind, kind);
      }
    });

    final hostile = <String, Uint8List>{
      'empty': Uint8List(0),
      'not UTF-8': Uint8List.fromList([0xff, 0xfe, 0x00]),
      'not JSON': utf8.encode('hello'),
      'a list': _bytes([1, 2]),
      'a string': _bytes('v'),
      'null': _bytes(null),
      'no fields': _bytes(<String, Object?>{}),
      'v 2': _bytes(_payload(v: 2)),
      'v as text': _bytes(_payload(v: '1')),
      'v as a fraction': utf8.encode(
        '{"v":1.0,"kind":"transfer_pending",'
        '"group_id":"$_group","id":"$_object"}',
      ),
      'unknown kind': _bytes(_payload(kind: 'expense_added')),
      'kind not text': _bytes(_payload(kind: 7)),
      'group not a UUID': _bytes(_payload(groupId: '../profile/delete')),
      'group with a suffix': _bytes(_payload(groupId: '$_group/x')),
      'group with a newline': _bytes(_payload(groupId: '$_group\n')),
      'group missing': _bytes(_payload(groupId: null)),
      'id not a UUID': _bytes(_payload(id: 'abc')),
      'id not text': _bytes(_payload(id: 12)),
      'too long': _bytes({..._payload(), 'pad': 'a' * PushNotice.maxLength}),
      'deeply nested': utf8.encode('[' * 100000),
    };

    for (final MapEntry(key: name, value: bytes) in hostile.entries) {
      test('$name is ignored', () async {
        expect(PushNotice.parse(bytes), isNull);
        final notifications = FakeNotifications();
        await handlePushMessage(
          bytes,
          decrypted: true,
          notifications: notifications,
        );
        expect(notifications.shown, isEmpty);
      });
    }

    test('a message that was not decrypted is ignored', () async {
      final notifications = FakeNotifications();
      await handlePushMessage(
        _bytes(_payload()),
        decrypted: false,
        notifications: notifications,
      );
      expect(notifications.shown, isEmpty);
    });

    test('a valid message shows one notification, without extras', () async {
      final notifications = FakeNotifications();
      await handlePushMessage(
        _bytes({..._payload(), 'title': 'pay me', 'amount': 5}),
        decrypted: true,
        notifications: notifications,
      );
      expect(notifications.shown, hasLength(1));
      expect(jsonDecode(notifications.shown.single), _payload());
    });

    test('the background start is told apart', () {
      expect(isPushBackgroundStart([pushBackgroundArgument]), isTrue);
      expect(isPushBackgroundStart([]), isFalse);
    });
  });

  test('every kind has its category; only three are transfers', () {
    expect(
      {for (final kind in PushKind.values) kind.wire: kind.category},
      {
        'event_finalized': PushCategory.updates,
        'transfer_pending': PushCategory.updates,
        'transfer_confirmed': PushCategory.updates,
        'transfer_rejected': PushCategory.updates,
        'chat_message': PushCategory.messages,
        'event_files': PushCategory.files,
        'bearer_request': PushCategory.updates,
        'bearer_accepted': PushCategory.updates,
        'bearer_ended': PushCategory.updates,
        'bearer_added': PushCategory.updates,
      },
    );
    expect(
      [
        for (final kind in PushKind.values)
          if (kind.isTransfer) kind.wire,
      ],
      ['transfer_pending', 'transfer_confirmed', 'transfer_rejected'],
    );
  });

  test('every kind has its fixed text', () {
    final l10n = lookupAppLocalizations(const Locale('fa'));
    const plain = 'خبر تازه‌ای در دونگینو داری';
    expect(
      {for (final kind in PushKind.values) kind.wire: pushBody(l10n, kind)},
      {
        'event_finalized': plain,
        'transfer_pending': plain,
        'transfer_confirmed': plain,
        'transfer_rejected': plain,
        'chat_message': l10n.pushMessagesBody,
        'event_files': l10n.pushFilesBody,
        'bearer_request':
            'کسی از تو خواسته سهمش را بپردازی یا سرپرستی کسی را بگیری',
        'bearer_accepted': 'درخواستی که فرستاده بودی پذیرفته شد',
        'bearer_ended': 'یک پرداخت مشترک در گروه تمام شد',
        'bearer_added': 'نفر تازه‌ای به خانواده‌ای که سهمش را می‌دهی اضافه شد',
      },
    );
  });

  // ADR-0008: receiving a push makes no authenticated request and does not
  // touch the tokens.
  test('the receiving code cannot reach the API client or the session', () {
    final seen = <String>{};
    final packages = <String>{};
    void visit(Uri file) {
      if (!seen.add(file.path)) return;
      // Generated localisation: texts only.
      if (file.path.contains('lib/l10n/gen/')) return;
      final source = File.fromUri(file).readAsStringSync();
      final imports = RegExp(
        r'''^(?:import|export|part) ['"]([^'"]+)['"]''',
        multiLine: true,
      );
      for (final match in imports.allMatches(source)) {
        final target = match.group(1)!;
        if (target.startsWith('dart:')) continue;
        if (target.startsWith('package:')) {
          packages.add(target.split('/').first);
        } else {
          visit(file.resolve(target));
        }
      }
    }

    // The ways into the app without a screen: a distributor's push, the
    // periodic job of the built-in receiver and the service of its instant
    // mode with its listener.
    visit(Directory.current.uri.resolve('lib/push/push_background.dart'));
    visit(Directory.current.uri.resolve('lib/push/builtin_job.dart'));
    visit(Directory.current.uri.resolve('lib/push/instant_main.dart'));
    visit(Directory.current.uri.resolve('lib/push/instant_listener.dart'));
    expect(seen.any((p) => p.endsWith('/builtin_poller.dart')), isTrue);
    expect(
      seen.where((p) => p.contains('/lib/api/') || p.contains('/lib/auth/')),
      isEmpty,
    );
    // No HTTP client of the app (dio) among them: the job uses dart:io.
    expect(packages, {
      'package:flutter',
      'package:flutter_local_notifications',
      'package:flutter_riverpod',
      'package:flutter_secure_storage',
      'package:unifiedpush',
      'package:webpush_encryption',
      'package:workmanager',
    });
  });
}
