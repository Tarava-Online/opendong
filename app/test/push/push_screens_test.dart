import 'dart:async';
import 'dart:convert';

import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/group_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/chat/event_chat_screen.dart';
import 'package:dongino/features/events/event_files_screen.dart';
import 'package:dongino/features/groups/group_screen.dart';
import 'package:dongino/features/profile/notification_section.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/push/builtin_store.dart';
import 'package:dongino/push/push_message.dart';
import 'package:dongino/push/push_platform.dart';
import 'package:dongino/push/push_registration.dart';
import 'package:dongino/router/app_router.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/builtin_push.dart';
import '../helpers/fakes.dart';
import '../helpers/profile.dart';
import '../helpers/push.dart';
import '../helpers/test_app.dart';

const _title = 'اعلان‌ها در این دستگاه';
const _unavailable = 'اعلان‌ها روی این سرور در دسترس نیست';
const _put = 'PUT /v1/me/push/subscription';
const _delete = 'DELETE /v1/me/push/subscription';

SwitchListTile _tile(WidgetTester tester) =>
    tester.widget<SwitchListTile>(find.widgetWithText(SwitchListTile, _title));

Future<void> _toggle(WidgetTester tester) =>
    tapVisible(tester, find.text(_title));

Future<PushFakes> _open(WidgetTester tester, [PushFakes? fakes]) async {
  final push = fakes ?? PushFakes();
  await pumpApp(tester, overrides: push.overrides);
  await tester.tap(find.text('پروفایل'));
  await tester.pumpAndSettle();
  await tester.scrollUntilVisible(
    find.text(_title),
    200,
    scrollable: find.byType(Scrollable).last,
  );
  return push;
}

/// A phone that was turned on before.
PushFakes _subscribed() => PushFakes()
  ..subscribed = true
  ..distributor.chosen = 'io.heckel.ntfy';

/// The button is below the fold of the lazy profile list.
Future<void> _logout(WidgetTester tester) async {
  final button = find.text('خروج از حساب');
  await tester.scrollUntilVisible(
    button,
    300,
    scrollable: find.byType(Scrollable).first,
  );
  await tapVisible(tester, button);
}

void main() {
  setUpAll(loadAppFonts);

  group('setting', () {
    testWidgets('a build that asks for no app: hidden when nothing can '
        'deliver', (tester) async {
      final push = PushFakes()..distributor.installed = [];
      await pumpApp(
        tester,
        overrides: [
          ...push.overrides,
          mayAskForDistributorProvider.overrideWithValue(false),
        ],
      );
      await tester.tap(find.text('پروفایل'));
      await tester.pumpAndSettle();
      expect(find.text(_title, skipOffstage: false), findsNothing);
      expect(find.byType(SwitchListTile, skipOffstage: false), findsNothing);
    });

    testWidgets('off: nothing is registered or asked', (tester) async {
      final push = await _open(tester);
      expect(_tile(tester).value, isFalse);
      expect(_tile(tester).onChanged, isNotNull);
      expect(push.distributor.registrations, 0);
      expect(push.notifications.permissionRequests, 0);
      expect(push.log, ['GET /v1/me/push']);
    });

    testWidgets('disabled when the server has push off', (tester) async {
      await _open(tester, PushFakes()..enabled = false);
      expect(find.text(_unavailable), findsOneWidget);
      expect(_tile(tester).onChanged, isNull);
    });

    testWidgets('disabled on a server without the endpoints', (tester) async {
      await _open(tester, PushFakes()..missing = true);
      expect(find.text(_unavailable), findsOneWidget);
      expect(_tile(tester).onChanged, isNull);
    });

    testWidgets('turning on sends the endpoint and keys', (tester) async {
      final push = await _open(tester);
      await _toggle(tester);
      expect(_tile(tester).value, isTrue);
      expect(push.notifications.permissionRequests, 1);
      expect(push.distributor.registrations, 1);
      expect(push.puts.single.body, {
        'endpoint': pushEndpoint.url,
        'keys': {'p256dh': pushEndpoint.p256dh, 'auth': pushEndpoint.auth},
      });
    });

    testWidgets('permission denied stays off', (tester) async {
      final push = await _open(
        tester,
        PushFakes()..notifications.allowed = false,
      );
      await _toggle(tester);
      expect(_tile(tester).value, isFalse);
      expect(find.textContaining('اجازه نمایش اعلان'), findsOneWidget);
      expect(push.distributor.registrations, 0);
    });

    testWidgets('no distributor: how to get one, and off', (tester) async {
      final push = await _open(
        tester,
        PushFakes()..distributor.installed = [],
      );
      await _toggle(tester);
      expect(_tile(tester).value, isFalse);
      expect(find.textContaining('ntfy را نصب کن'), findsOneWidget);
      expect(find.textContaining(pushServer), findsOneWidget);
      expect(push.distributor.registrations, 0);
      expect(push.puts, isEmpty);
    });

    testWidgets('several distributors: the user picks', (tester) async {
      final push = await _open(
        tester,
        PushFakes()
          ..distributor.installed = ['io.heckel.ntfy', 'org.example.other'],
      );
      await _toggle(tester);
      expect(push.distributor.registrations, 0);
      await tester.tap(find.text('org.example.other'));
      await tester.pumpAndSettle();
      expect(push.distributor.chosen, 'org.example.other');
      expect(_tile(tester).value, isTrue);
    });

    testWidgets('a failed registration stays off', (tester) async {
      final push = await _open(tester, PushFakes()..distributor.endpoint = null);
      await _toggle(tester);
      expect(_tile(tester).value, isFalse);
      expect(push.puts, isEmpty);
    });

    testWidgets('a server that is not allowed is named', (tester) async {
      final push = await _open(
        tester,
        PushFakes()..putError = (422, 'invalid_push_endpoint'),
      );
      await _toggle(tester);
      expect(_tile(tester).value, isFalse);
      expect(find.textContaining('مجاز نیست'), findsOneWidget);
      expect(find.textContaining(pushServer), findsOneWidget);
      expect(push.distributor.unregistrations, greaterThan(0));
    });

    testWidgets('too many requests: a message, and off', (tester) async {
      await _open(tester, PushFakes()..putError = (429, 'rate_limited'));
      await _toggle(tester);
      expect(_tile(tester).value, isFalse);
      expect(find.textContaining('تلاش‌های زیاد'), findsOneWidget);
    });

    testWidgets('turning off deletes and unregisters', (tester) async {
      final push = await _open(tester, _subscribed());
      expect(_tile(tester).value, isTrue);
      await _toggle(tester);
      expect(_tile(tester).value, isFalse);
      expect(push.log, contains(_delete));
      expect(push.distributor.unregistrations, 1);
    });

    testWidgets('turning off stays on when the server fails', (tester) async {
      final push = await _open(tester, _subscribed()..failDelete = true);
      await _toggle(tester);
      expect(_tile(tester).value, isTrue);
      expect(push.distributor.unregistrations, 0);
    });
  });

  group('endpoint', () {
    testWidgets('sent again at the start and when it changes', (tester) async {
      final push = await _open(tester, _subscribed());
      expect(push.distributor.registrations, 1);
      expect(push.puts, hasLength(1));

      push.distributor.listener!.onEndpoint(
        const PushEndpointData(
          url: 'https://ntfy.example.org/upNew',
          p256dh: 'k',
          auth: 'a',
        ),
      );
      await tester.pumpAndSettle();
      expect(push.puts, hasLength(2));
      expect(
        (push.puts.last.body! as Map)['endpoint'],
        'https://ntfy.example.org/upNew',
      );
    });

    testWidgets('a new one that is not allowed turns it off', (tester) async {
      final push = await _open(tester, _subscribed());
      push.putError = (422, 'invalid_push_endpoint');
      push.distributor.listener!.onEndpoint(pushEndpoint);
      await tester.pumpAndSettle();
      expect(_tile(tester).value, isFalse);
      expect(find.textContaining(pushServer), findsOneWidget);
      expect(push.log, contains(_delete));
    });

    testWidgets('ignored while off', (tester) async {
      final push = await _open(tester);
      push.distributor.listener!.onEndpoint(pushEndpoint);
      await tester.pumpAndSettle();
      expect(push.log, isNot(contains(_put)));
    });
  });

  group('built-in receiver', () {
    const delayed = '۱۵ دقیقه یا بیشتر';

    /// A server that names its own push server, and the real combined
    /// distributor.
    Future<(PushFakes, BuiltInFakes)> open(
      WidgetTester tester, {
      FakeDistributor? apps,
      bool subscribed = false,
      bool mayAsk = true,
      String? appServer = pushServer,
    }) async {
      final push = PushFakes()
        ..subscribed = subscribed
        ..appServer = appServer;
      final own = BuiltInFakes(apps: apps, notifications: push.notifications);
      await pumpApp(
        tester,
        overrides: [
          ...push.profile.overrides,
          pushPlatformProvider.overrideWithValue(
            PushPlatform(
              distributor: own.distributor,
              notifications: own.notifications,
            ),
          ),
          mayAskForDistributorProvider.overrideWithValue(mayAsk),
        ],
      );
      await tester.tap(find.text('پروفایل'));
      await tester.pumpAndSettle();
      return (push, own);
    }

    /// Key generation is real work outside the test's fake clock.
    Future<void> toggle(WidgetTester tester) async {
      await tester.scrollUntilVisible(
        find.text(_title),
        200,
        scrollable: find.byType(Scrollable).last,
      );
      await _toggle(tester);
    }

    testWidgets('without a distributor app it is used silently', (
      tester,
    ) async {
      final (push, own) = await open(tester, mayAsk: false);
      await toggle(tester);
      expect(find.byType(SimpleDialog), findsNothing);
      expect(_tile(tester).value, isTrue);
      expect(find.textContaining(delayed), findsOneWidget);
      expect(own.scheduler.scheduled, isTrue);
      final body = push.puts.single.body! as Map;
      expect(body['endpoint'], startsWith('$pushServer/up'));
      expect(body['endpoint'], endsWith('?up=1'));

      await toggle(tester);
      expect(_tile(tester).value, isFalse);
      expect(own.storage.data, isEmpty);
      expect(own.scheduler.scheduled, isFalse);
    });

    testWidgets('next to a distributor app the user chooses', (tester) async {
      final (push, own) = await open(
        tester,
        apps: FakeDistributor(),
      );
      await toggle(tester);
      expect(find.text('io.heckel.ntfy'), findsOneWidget);
      expect(find.text('فوری'), findsOneWidget);
      await tester.tap(find.textContaining('خود دونگینو'));
      await tester.pumpAndSettle();
      expect(_tile(tester).value, isTrue);
      expect(own.apps.registrations, 0);
      expect(push.puts, hasLength(1));
    });

    testWidgets('a phone on a distributor app is not moved', (tester) async {
      final (push, own) = await open(
        tester,
        subscribed: true,
        apps: FakeDistributor()..chosen = 'io.heckel.ntfy',
      );
      expect(own.apps.registrations, 1);
      expect(own.storage.data, isEmpty);
      expect(
        (push.puts.single.body! as Map)['endpoint'],
        pushEndpoint.url,
      );
    });

    testWidgets('no own server: hidden where no app may be asked for', (
      tester,
    ) async {
      await open(tester, appServer: null, mayAsk: false);
      expect(find.text(_title, skipOffstage: false), findsNothing);
    });

    testWidgets('logout removes the keys and the job', (tester) async {
      final (_, own) = await open(tester);
      await toggle(tester);
      await _logout(tester);
      expect(own.storage.data, isEmpty);
      expect(own.scheduler.scheduled, isFalse);
    });

    final instant = find.byKey(const Key('push-instant'));
    const hint = 'خبر پیام‌ها، عکس‌ها، نهایی شدن دورهمی‌ها و پرداخت‌ها';

    Future<void> toggleInstant(WidgetTester tester) async {
      await tester.scrollUntilVisible(
        instant,
        200,
        scrollable: find.byType(Scrollable).last,
      );
      await tapVisible(tester, instant);
    }

    bool instantValue(WidgetTester tester) =>
        tester.widget<SwitchListTile>(instant).value;

    testWidgets('instant mode is offered only while it is on', (tester) async {
      await open(tester);
      expect(instant, findsNothing);
      await toggle(tester);
      expect(instant, findsOneWidget);
      expect(instantValue(tester), isFalse);
      expect(find.text('اعلان فوری'), findsOneWidget);
      await toggle(tester);
      expect(instant, findsNothing);
    });

    testWidgets('instant mode is not offered with a distributor app', (
      tester,
    ) async {
      await open(
        tester,
        subscribed: true,
        apps: FakeDistributor()..chosen = 'io.heckel.ntfy',
      );
      expect(instant, findsNothing);
    });

    testWidgets('instant mode starts and stops the service', (tester) async {
      final (_, own) = await open(tester);
      await toggle(tester);
      expect(own.service.calls, isNot(contains('start')));
      expect(find.textContaining(delayed), findsOneWidget);

      await toggleInstant(tester);
      expect(instantValue(tester), isTrue);
      expect(own.service.running, isTrue);
      expect(await own.store.readInstant(), isTrue);
      expect(find.textContaining(delayed), findsNothing);
      expect(find.textContaining(hint), findsOneWidget);

      await toggleInstant(tester);
      expect(instantValue(tester), isFalse);
      expect(own.service.running, isFalse);
      expect(find.textContaining(delayed), findsOneWidget);
    });

    testWidgets('turning notifications off ends instant mode', (tester) async {
      final (_, own) = await open(tester);
      await toggle(tester);
      await toggleInstant(tester);
      await toggle(tester);
      expect(own.service.running, isFalse);
      expect(own.storage.data, isEmpty);
      await toggle(tester);
      expect(instantValue(tester), isFalse);
    });

    testWidgets('logout stops the service', (tester) async {
      final (_, own) = await open(tester);
      await toggle(tester);
      await toggleInstant(tester);
      await _logout(tester);
      expect(own.service.running, isFalse);
      expect(own.storage.data, isEmpty);
    });

    testWidgets('an expired session stops the service', (tester) async {
      final (_, own) = await open(tester);
      await toggle(tester);
      await toggleInstant(tester);
      unawaited(
        containerOf(tester)
            .read(authControllerProvider.notifier)
            .sessionExpired(),
      );
      await tester.pumpAndSettle();
      expect(own.service.running, isFalse);
      expect(own.storage.data, isEmpty);
    });

    testWidgets('a stored choice is shown and resumed at the start', (
      tester,
    ) async {
      final push = PushFakes()
        ..subscribed = true
        ..appServer = pushServer;
      final own = BuiltInFakes(notifications: push.notifications);
      // Stored without the distributor: its queue belongs to the test's zone.
      await own.storage.write(
        BuiltInPushStore.subscriptionKey,
        jsonEncode({
          'origin': pushServer,
          'topic': 'upAAAAAAAAAAAA',
          'keys': 'replaced at the registration',
        }),
      );
      await own.storage.write(BuiltInPushStore.instantKey, 'true');
      await pumpApp(
        tester,
        overrides: [
          ...push.profile.overrides,
          pushPlatformProvider.overrideWithValue(
            PushPlatform(
              distributor: own.distributor,
              notifications: own.notifications,
            ),
          ),
        ],
      );
      await tester.tap(find.text('پروفایل'));
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(
        instant,
        200,
        scrollable: find.byType(Scrollable).last,
      );
      expect(instantValue(tester), isTrue);
      expect(own.service.running, isTrue);
    });

    testWidgets('coming back to the app looks for messages', (tester) async {
      final (_, own) = await open(tester);
      await toggle(tester);
      final before = own.fetched.length;
      for (final state in [
        AppLifecycleState.inactive,
        AppLifecycleState.resumed,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
      await tester.pumpAndSettle();
      expect(own.fetched.length, before + 1);
    });
  });

  group('end of the session', () {
    testWidgets('logout deletes before it revokes', (tester) async {
      final push = await _open(tester, _subscribed());
      await _logout(tester);
      expect(
        push.log.indexOf(_delete),
        lessThan(push.log.indexOf('POST /v1/auth/logout')),
      );
      expect(push.log, contains(_delete));
      expect(push.distributor.unregistrations, greaterThan(0));
      expect(push.notifications.cancels, greaterThan(0));
      expect(push.profile.kv.data[SessionStore.refreshTokenKey], isNull);
    });

    testWidgets('no upload once the session is ending', (tester) async {
      final push = await _open(tester, _subscribed());
      final registration = containerOf(tester).read(pushRegistrationProvider)!;
      // Awaited only after pumping: the clock of a widget test does not run by itself.
      final ending = registration.endSession(deleteSubscription: true);
      await tester.pumpAndSettle();
      await ending;
      // The log already holds the upload of the app start.
      final before = push.log.length;
      final upload = registration.upload(
        const PushEndpointData(url: 'https://ntfy.sh/upX', p256dh: 'k', auth: 'a'),
        epoch: registration.epoch,
      );
      await tester.pumpAndSettle();
      expect(await upload, isFalse);
      expect(push.log.skip(before), isNot(contains(_put)));
    });

    testWidgets('a failure never blocks logout', (tester) async {
      final push = await _open(
        tester,
        _subscribed()
          ..failDelete = true
          ..distributor.failUnregister = true,
      );
      await _logout(tester);
      expect(push.log, contains('POST /v1/auth/logout'));
      expect(push.profile.kv.data[SessionStore.refreshTokenKey], isNull);
    });

    testWidgets('an expired session unregisters', (tester) async {
      final push = await _open(tester, _subscribed());
      unawaited(
        containerOf(tester)
            .read(authControllerProvider.notifier)
            .sessionExpired(),
      );
      await tester.pumpAndSettle();
      expect(push.distributor.unregistrations, greaterThan(0));
    });
  });

  group('tap', () {
    const mine = '0b9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d11';
    const second = '1c9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d22';

    String payload(String kind, String groupId) => jsonEncode({
      'v': 1,
      'kind': kind,
      'group_id': groupId,
      'id': '5c1d2e3f-1111-4222-8333-444455556666',
    });

    Future<void> pump(WidgetTester tester, PushFakes push) {
      push.profile.groups = () => _TwoGroups(mine, second);
      return pumpApp(tester, overrides: push.overrides);
    }

    int tab(WidgetTester tester) => tester
        .widget<NavigationBar>(find.byType(NavigationBar))
        .selectedIndex;

    testWidgets('a transfer opens the settlement of its group', (tester) async {
      final push = PushFakes()
        ..notifications.launchPayload = payload('transfer_pending', second);
      await pump(tester, push);
      expect(tab(tester), 1);
      expect(containerOf(tester).read(currentGroupProvider)!.id, second);
    });

    testWidgets('an event opens the events of its group', (tester) async {
      final push = PushFakes();
      await pump(tester, push);
      await tester.tap(find.text('پروفایل'));
      await tester.pumpAndSettle();
      push.notifications.onTap!(payload('event_finalized', second));
      await tester.pumpAndSettle();
      expect(tab(tester), 0);
      expect(containerOf(tester).read(currentGroupProvider)!.id, second);
    });

    testWidgets('an unknown group shows the home', (tester) async {
      final push = PushFakes();
      await pump(tester, push);
      push.notifications.onTap!(
        payload('transfer_rejected', '9c9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d99'),
      );
      await tester.pumpAndSettle();
      expect(tab(tester), 0);
      expect(containerOf(tester).read(currentGroupProvider)!.id, mine);
    });

    const event = '5c1d2e3f-1111-4222-8333-444455556666';

    testWidgets('a chat message opens the chat of its event', (tester) async {
      final push = PushFakes();
      await pump(tester, push);
      push.notifications.onTap!(payload('chat_message', second));
      // The chat may show a spinner: it never settles.
      for (var i = 0; i < 10; i++) {
        await tester.pump(const Duration(milliseconds: 200));
      }
      final chat = tester.widget<EventChatScreen>(find.byType(EventChatScreen));
      expect(chat.eventId, event);
      expect(containerOf(tester).read(currentGroupProvider)!.id, second);
      expect(push.notifications.cancelled, [PushCategory.messages]);
      // The fake server knows no such event: the usual handling, no crash.
      expect(tester.takeException(), isNull);
      containerOf(tester).read(appRouterProvider).pop();
      await tester.pumpAndSettle();
      expect(tab(tester), 0);
    });

    testWidgets('shared files open the gallery of their event', (tester) async {
      final push = PushFakes();
      await pump(tester, push);
      push.notifications.onTap!(payload('event_files', second));
      await tester.pumpAndSettle();
      final gallery = tester.widget<EventFilesScreen>(
        find.byType(EventFilesScreen),
      );
      expect(gallery.eventId, event);
      expect(gallery.groupId, second);
      expect(push.notifications.cancelled, [PushCategory.files]);
      expect(tester.takeException(), isNull);
      containerOf(tester).read(appRouterProvider).pop();
      await tester.pumpAndSettle();
      expect(tab(tester), 0);
    });

    for (final kind in [
      'bearer_request',
      'bearer_accepted',
      'bearer_ended',
      'bearer_added',
    ]) {
      testWidgets('$kind opens the page of its group', (tester) async {
        final push = PushFakes();
        push.gets['/v1/groups/$second'] = groupJson(id: second);
        push.gets['/v1/groups/$second/people'] = <Object>[];
        await pump(tester, push);
        push.notifications.onTap!(payload(kind, second));
        await tester.pumpAndSettle();
        expect(find.byType(GroupScreen), findsOneWidget);
        expect(containerOf(tester).read(currentGroupProvider)!.id, second);
        expect(tester.takeException(), isNull);
        containerOf(tester).read(appRouterProvider).pop();
        await tester.pumpAndSettle();
        expect(find.byType(GroupScreen), findsNothing);
        expect(tab(tester), 0);
      });

      testWidgets('$kind of an unknown group shows the home', (tester) async {
        final push = PushFakes();
        await pump(tester, push);
        push.notifications.onTap!(
          payload(kind, '9c9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d99'),
        );
        await tester.pumpAndSettle();
        expect(find.byType(GroupScreen), findsNothing);
        expect(tab(tester), 0);
        expect(containerOf(tester).read(currentGroupProvider)!.id, mine);
      });
    }

    for (final (kind, category) in [
      ('chat_message', PushCategory.messages),
      ('event_files', PushCategory.files),
    ]) {
      testWidgets('$kind: dismissed on coming back to its open screen', (
        tester,
      ) async {
        // The chat may show a spinner: it never settles.
        Future<void> frames() async {
          for (var i = 0; i < 10; i++) {
            await tester.pump(const Duration(milliseconds: 200));
          }
        }

        Future<void> awayAndBack() async {
          for (final state in [
            AppLifecycleState.inactive,
            AppLifecycleState.resumed,
          ]) {
            tester.binding.handleAppLifecycleStateChanged(state);
          }
          await frames();
        }

        final push = PushFakes();
        await pump(tester, push);
        push.notifications.onTap!(payload(kind, second));
        await frames();
        push.notifications.cancelled.clear();

        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.inactive,
        );
        await frames();
        expect(push.notifications.cancelled, isEmpty);
        await awayAndBack();
        expect(push.notifications.cancelled, [category]);

        containerOf(tester).read(appRouterProvider).pop();
        await frames();
        push.notifications.cancelled.clear();
        await awayAndBack();
        expect(push.notifications.cancelled, isEmpty);
      });
    }

    for (final kind in ['chat_message', 'event_files']) {
      testWidgets('$kind of an unknown group shows the events', (tester) async {
        final push = PushFakes();
        await pump(tester, push);
        await tester.tap(find.text('پروفایل'));
        await tester.pumpAndSettle();
        push.notifications.onTap!(
          payload(kind, '9c9a6a3e-6b0e-4a39-9f0d-0f3f6a1c2d99'),
        );
        await tester.pumpAndSettle();
        expect(tab(tester), 0);
        expect(find.byType(EventChatScreen), findsNothing);
        expect(find.byType(EventFilesScreen), findsNothing);
        expect(push.notifications.cancelled, isEmpty);
      });
    }

    testWidgets('signed out: the login screen, no crash', (tester) async {
      final push = PushFakes()
        ..notifications.launchPayload = payload('transfer_pending', mine);
      push.profile.kv.data.clear();
      await pump(tester, push);
      expect(find.byType(NavigationBar), findsNothing);
      expect(tester.takeException(), isNull);
      expect(push.log, isEmpty);
    });
  });

  test('push error codes are read', () {
    expect(ApiErrorCode.fromWire('push_disabled'), ApiErrorCode.pushDisabled);
  });
}

/// Two groups with UUIDs, without any request.
class _TwoGroups extends FixedGroupsController {
  _TwoGroups(this.first, this.second);

  final String first;
  final String second;

  @override
  GroupsState build() => GroupsState(
    groups: [
      for (final id in [first, second]) Group.fromJson(groupJson(id: id)),
    ],
    selectedId: first,
  );
}
