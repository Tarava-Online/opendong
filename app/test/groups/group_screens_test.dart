import 'dart:async';

import 'package:dio/dio.dart';
import 'package:dongino/api/group_models.dart';
import 'package:dongino/api/groups_api.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/groups/create_group.dart';
import 'package:dongino/features/groups/group_screen.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _shell = 'دورهمی جدید';
const _start = 'شروع با گروه';
const _neutral = 'اگر این شماره حساب داشته باشد یا بسازد، دعوت را می‌بیند';

Finder _inside(Finder of, String text) =>
    find.descendant(of: of, matching: find.text(text));

Finder _row(String id) => find.byKey(Key('person-$id'));

/// Opens the menu of a person's row.
Future<void> _personMenu(WidgetTester tester, String id) => tapVisible(
  tester,
  find.descendant(of: _row(id), matching: find.byType(IconButton)),
);

/// [person] with a pending request of the caller to [to].
Map<String, Object?> _asked(
  Map<String, Object?> person,
  String to, {
  String kind = 'bearer',
}) => {
  ...person,
  'bearer_request': {
    'id': 'r1',
    'kind': kind,
    'to_person_id': to,
    'expires_at': '2026-12-30T08:00:00Z',
  },
};

/// The people a picker offers.
List<String?> _offered(
  WidgetTester tester, [
  String picker = 'bearer-picker',
]) => [
  for (final item
      in tester
          .widget<DropdownButton<String>>(
            find.descendant(
              of: find.byKey(Key(picker)),
              matching: find.byType(DropdownButton<String>),
            ),
          )
          .items!)
    item.value,
];

Future<void> _pick(WidgetTester tester, String picker, String name) async {
  await tapVisible(tester, find.byKey(Key(picker)));
  await tester.tap(find.text(name).last);
  await tester.pumpAndSettle();
}

/// The page of group [id] is open on top of the events tab, and it is the
/// current group; Back then leads to the events.
Future<void> _expectGroupPageThenBack(
  WidgetTester tester,
  String id, {
  required String name,
}) async {
  expect(find.byType(GroupScreen), findsOneWidget);
  expect(containerOf(tester).read(currentGroupProvider)!.id, id);
  expect(_inside(find.byType(GroupScreen), name), findsOneWidget);
  await tester.tap(find.byType(BackButton));
  await tester.pumpAndSettle();
  expect(find.byType(GroupScreen), findsNothing);
  expect(find.text(_shell), findsOneWidget);
  expect(_title(tester), name);
}

String _title(WidgetTester tester) => tester
    .widget<Text>(
      find.descendant(
        of: find.byTooltip('تغییر گروه'),
        matching: find.byType(Text),
      ),
    )
    .data!;

/// Creating a group answers when the test says so.
class _SlowCreate extends GroupsApi {
  _SlowCreate(super.dio, this.answer);

  final Future<ResponseBody> answer;

  @override
  Future<Group> createGroup({
    required String name,
    int? myWeightPermille,
  }) async {
    await answer;
    return Group.fromJson(groupJson(id: 'g9'));
  }
}

/// Secure storage whose invite code entry cannot be read or written.
class _NoInviteStorage extends MemoryKeyValueStore {
  _NoInviteStorage(super.initial);

  void _check(String key) {
    if (key == SessionStore.inviteCodesKey) {
      throw PlatformException(code: 'storage');
    }
  }

  @override
  Future<String?> read(String key) async {
    _check(key);
    return super.read(key);
  }

  @override
  Future<void> write(String key, String value) async {
    _check(key);
    await super.write(key, value);
  }
}

void main() {
  setUpAll(loadAppFonts);

  group('start screen', () {
    testWidgets('a user without a group lands on it and creates one', (
      tester,
    ) async {
      late final GroupsFakes fakes;
      fakes = GroupsFakes((r) {
        if (r.method == 'POST' && r.path == '/v1/groups') {
          return jsonBody(201, groupJson(id: 'g9', name: 'کوه‌نوردی'));
        }
        return null;
      }, groups: []);
      await openApp(tester, fakes);

      expect(find.text(_start), findsOneWidget);
      expect(find.byType(NavigationBar), findsNothing);
      // The form is a page of its own, behind the secondary button.
      expect(find.byType(TextFormField), findsNothing);
      await tapVisible(tester, find.text('ساخت گروه جدید'));

      // An empty name is caught here.
      await tapVisible(tester, find.byType(FilledButton));
      expect(find.text('این فیلد الزامی است'), findsOneWidget);
      expect(fakes.writes, isEmpty);

      await tester.enterText(fieldLabelled('نام گروه'), '  کوه‌نوردی ');
      await tapVisible(tester, find.textContaining('نوجوان'));
      await tapVisible(tester, find.byType(FilledButton));

      expect(fakes.writes.single.body, {
        'name': 'کوه‌نوردی',
        'my_weight_permille': 750,
      });
      await _expectGroupPageThenBack(tester, 'g9', name: 'کوه‌نوردی');
      expect(fakes.kv.data[SessionStore.lastGroupIdKey], 'g9');
    });

    testWidgets('joins with a code after a preview', (tester) async {
      final fakes = GroupsFakes((r) {
        if (r.path == '/v1/invites/preview') {
          return jsonBody(200, {
            'group_name': 'سفر کیش',
            'member_count': 4,
            'expires_at': '2026-12-01T00:00:00Z',
            'already_member': false,
          });
        }
        if (r.path == '/v1/invites/accept') {
          return jsonBody(200, groupJson(id: 'g2', name: 'سفر کیش'));
        }
        return null;
      }, groups: []);
      await openApp(tester, fakes);
      await tapVisible(tester, find.text('کد دعوت دارم'));

      // Persian letters: refused by format, nothing sent.
      await tester.enterText(find.byType(TextFormField), 'سلام');
      await tapVisible(tester, find.text('بررسی کد'));
      expect(find.textContaining('مثل ABCDE-FGHJK'), findsOneWidget);
      expect(fakes.writes, isEmpty);

      await tester.enterText(find.byType(TextFormField), ' abcde fghjk ');
      await tapVisible(tester, find.text('بررسی کد'));
      expect(fakes.writes.single.body, {'code': 'ABCDEFGHJK'});
      expect(find.text('سفر کیش'), findsOneWidget);
      expect(find.text('۴ عضو'), findsOneWidget);

      // Another code: the preview belongs to the old one.
      await tester.enterText(find.byType(TextFormField), 'abcde fghjm');
      await tester.pumpAndSettle();
      expect(find.text('سفر کیش'), findsNothing);
      await tester.enterText(find.byType(TextFormField), 'abcde-fghjk');
      await tapVisible(tester, find.text('بررسی کد'));

      await tapVisible(tester, find.text('پیوستن'));
      expect(fakes.writes.last.path, '/v1/invites/accept');
      expect(fakes.writes.last.body, {'code': 'ABCDEFGHJK'});
      await _expectGroupPageThenBack(tester, 'g2', name: 'سفر کیش');
    });

    testWidgets('the invite preview shows a Jalali expiry', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.path == '/v1/invites/preview'
            ? jsonBody(200, {
                'group_name': 'سفر کیش',
                'member_count': 4,
                // Midday: the same day in every timezone.
                'expires_at': '2026-12-01T12:00:00Z',
                'already_member': false,
              })
            : null,
        groups: [],
      );
      await openApp(tester, fakes);
      await tapVisible(tester, find.text('کد دعوت دارم'));
      await tester.enterText(find.byType(TextFormField), 'ABCDEFGHJK');
      await tapVisible(tester, find.text('بررسی کد'));
      expect(find.text('اعتبار تا ۱۰ آذر ۱۴۰۵'), findsOneWidget);
    });

    testWidgets('joining a group one is already in opens its page', (
      tester,
    ) async {
      final two = [groupJson(), groupJson(id: 'g2', name: 'همکاران')];
      final fakes = GroupsFakes((r) {
        if (r.path == '/v1/invites/preview') {
          return jsonBody(200, {
            'group_name': 'همکاران',
            'member_count': 2,
            'expires_at': '2026-12-01T12:00:00Z',
            'already_member': true,
          });
        }
        if (r.path == '/v1/invites/accept') return jsonBody(200, two[1]);
        return null;
      }, groups: two);
      await openApp(tester, fakes);
      await openSwitcher(tester);
      await tester.tap(find.text('پیوستن با کد دعوت'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextFormField), 'ABCDEFGHJK');
      await tapVisible(tester, find.text('بررسی کد'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'صفحه گروه'));
      await _expectGroupPageThenBack(tester, 'g2', name: 'همکاران');
    });

    testWidgets('a failed create stays on the form', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? errorBody(503, 'unavailable') : null,
        groups: [],
      );
      await openApp(tester, fakes);
      await tapVisible(tester, find.text('ساخت گروه جدید'));
      await tester.enterText(fieldLabelled('نام گروه'), 'کوه');
      await tapVisible(tester, find.byType(FilledButton));
      expect(find.byType(CreateGroupScreen), findsOneWidget);
      expect(find.byType(GroupScreen), findsNothing);
    });

    testWidgets('an answer after a logout opens nothing', (tester) async {
      final answer = Completer<ResponseBody>();
      final fakes = GroupsFakes((r) {
        if (r.path == '/v1/auth/logout') return jsonBody(204, null);
        return null;
      }, groups: []);
      await pumpApp(
        tester,
        overrides: [
          ...fakes.overrides,
          groupsApiProvider.overrideWith(
            (ref) => _SlowCreate(ref.watch(dioProvider), answer.future),
          ),
        ],
      );
      await tapVisible(tester, find.text('ساخت گروه جدید'));
      await tester.enterText(fieldLabelled('نام گروه'), 'کوه');
      await tester.ensureVisible(find.byType(FilledButton));
      await tester.tap(find.byType(FilledButton));
      await tester.pump();

      unawaited(
        containerOf(tester).read(authControllerProvider.notifier).logout(),
      );
      await tester.pumpAndSettle();
      answer.complete(jsonBody(201, groupJson(id: 'g9')));
      await tester.pumpAndSettle();

      expect(find.text('ورود به دونگینو'), findsOneWidget);
      expect(find.byType(GroupScreen), findsNothing);
    });

    for (final (status, code, message) in [
      (404, 'invalid_invite', 'این دعوت معتبر نیست'),
      (429, 'rate_limited', 'تلاش‌های زیاد'),
    ]) {
      testWidgets('join shows $code', (tester) async {
        final fakes = GroupsFakes(
          (r) => r.method == 'POST' ? errorBody(status, code) : null,
          groups: [],
        );
        await openApp(tester, fakes);
        await tapVisible(tester, find.text('کد دعوت دارم'));
        await tester.enterText(find.byType(TextFormField), 'ABCDEFGHJK');
        await tapVisible(tester, find.text('بررسی کد'));
        expect(find.textContaining(message), findsOneWidget);
        expect(find.text('پیوستن'), findsNothing);
      });
    }

    testWidgets('accepting a phone invite opens the group', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.path == '/v1/me/invites/m1/accept'
            ? jsonBody(200, groupJson(id: 'g3', name: 'سفر شمال'))
            : null,
        groups: [],
        invites: [myInviteJson()],
      );
      await openApp(tester, fakes);
      expect(find.text('سفر شمال'), findsOneWidget);
      expect(find.text('دعوت از طرف رضا'), findsOneWidget);

      await tapVisible(tester, find.text('پذیرفتن'));

      expect(fakes.writes.single.path, '/v1/me/invites/m1/accept');
      expect(containerOf(tester).read(groupsControllerProvider).invites, isEmpty);
      await _expectGroupPageThenBack(tester, 'g3', name: 'سفر شمال');
    });

    testWidgets('accepting from the invites screen opens that group', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.path == '/v1/me/invites/m1/accept'
            ? jsonBody(200, groupJson(id: 'g3', name: 'سفر شمال'))
            : null,
        invites: [myInviteJson()],
      );
      await openApp(tester, fakes);
      await openSwitcher(tester);
      await tester.tap(find.text('دعوت‌نامه‌ها (۱)'));
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('پذیرفتن'));
      await _expectGroupPageThenBack(tester, 'g3', name: 'سفر شمال');
    });

    testWidgets('declining removes the invite and stays', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.path == '/v1/me/invites/m1/decline'
            ? jsonBody(204, null)
            : null,
        groups: [],
        invites: [myInviteJson()],
      );
      await openApp(tester, fakes);
      await tapVisible(tester, find.text('رد کردن'));
      expect(find.text('سفر شمال'), findsNothing);
      expect(find.text(_start), findsOneWidget);
    });

    testWidgets('the account stays reachable, events do not', (tester) async {
      final fakes = GroupsFakes((r) => null, groups: []);
      await openApp(tester, fakes);
      await tapVisible(tester, find.byTooltip('پروفایل'));
      // Below the fold of the test window.
      await tester.scrollUntilVisible(
        find.text('خروج از حساب'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text('خروج از حساب'), findsOneWidget);
      await tester.tap(find.text('دورهمی‌ها'));
      await tester.pumpAndSettle();
      expect(find.text(_start), findsOneWidget);
    });
  });

  group('switcher', () {
    final two = [groupJson(), groupJson(id: 'g2', name: 'همکاران')];

    testWidgets('opens the remembered group and switches', (tester) async {
      final fakes = GroupsFakes((r) => null, groups: two, lastGroupId: 'g2');
      await openApp(tester, fakes);
      expect(_title(tester), 'همکاران');

      await openSwitcher(tester);
      // The group page has its own button in the app bar.
      expect(find.text('صفحه گروه'), findsNothing);
      for (final entry in [
        'ساخت گروه',
        'پیوستن با کد دعوت',
        'دعوت‌نامه‌ها',
      ]) {
        expect(find.text(entry), findsOneWidget, reason: entry);
      }
      await tester.tap(
        find.widgetWithText(CheckedPopupMenuItem<VoidCallback>, 'رفقای کوه'),
      );
      await tester.pumpAndSettle();

      expect(_title(tester), 'رفقای کوه');
      expect(fakes.kv.data[SessionStore.lastGroupIdKey], 'g1');
    });

    testWidgets('falls back to the first group', (tester) async {
      final fakes = GroupsFakes((r) => null, groups: two, lastGroupId: 'gone');
      await openApp(tester, fakes);
      expect(_title(tester), 'رفقای کوه');
    });

    testWidgets('a dot marks pending invites', (tester) async {
      final fakes = GroupsFakes((r) => null, invites: [myInviteJson()]);
      await openApp(tester, fakes);
      expect(tester.widget<Badge>(find.byType(Badge)).isLabelVisible, isTrue);

      await openSwitcher(tester);
      await tester.tap(find.text('دعوت‌نامه‌ها (۱)'));
      await tester.pumpAndSettle();
      expect(find.text('سفر شمال'), findsOneWidget);
    });

    testWidgets('no invites, no dot', (tester) async {
      await openApp(tester, GroupsFakes((r) => null));
      expect(tester.widget<Badge>(find.byType(Badge)).isLabelVisible, isFalse);
    });

    testWidgets('creates another group', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST'
            ? jsonBody(201, groupJson(id: 'g2', name: 'همکاران'))
            : null,
      );
      await openApp(tester, fakes);
      await openSwitcher(tester);
      await tester.tap(find.text('ساخت گروه'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextFormField), 'همکاران');
      await tapVisible(tester, find.byType(FilledButton));
      await _expectGroupPageThenBack(tester, 'g2', name: 'همکاران');
    });

    testWidgets('a long group name fits beside the group button', (
      tester,
    ) async {
      final long = 'گروه دوستان قدیمی کوه‌نوردی و سفر آخر هفته ' * 3;
      final fakes = GroupsFakes((r) => null, groups: [groupJson(name: long)]);
      // 360 dp wide; an overflow would fail the test.
      await openApp(tester, fakes);
      expect(find.byTooltip('صفحه گروه'), findsOneWidget);
      await openSwitcher(tester);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a failed load offers a retry', (tester) async {
      var fail = true;
      final fakes = GroupsFakes(
        (r) => fail && r.path == '/v1/groups'
            ? errorBody(503, 'unavailable')
            : null,
      );
      await openApp(tester, fakes);
      expect(find.text('گروه‌ها دریافت نشدند'), findsOneWidget);
      fail = false;
      await tapVisible(tester, find.text('تلاش دوباره'));
      expect(_title(tester), 'رفقای کوه');
    });

    testWidgets('logging out forgets the groups in memory', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.path == '/v1/auth/logout' ? jsonBody(204, null) : null,
      );
      await openApp(tester, fakes);
      final container = containerOf(tester);
      // Not awaited: the fake request only completes while frames are pumped.
      unawaited(container.read(authControllerProvider.notifier).logout());
      await tester.pumpAndSettle();
      expect(container.read(groupsControllerProvider).groups, isNull);
      expect(find.text('ورود به دونگینو'), findsOneWidget);
    });
  });

  group('group screen', () {
    testWidgets('shows people by household with weights and badges', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => null,
        groups: [groupJson(members: 3, people: 5, custodianId: 'p2')],
        people: [
          ...twoHouseholds(),
          personJson('p5', name: null, bearer: 'p2'),
        ],
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);

      expect(find.text('۳ عضو • ۵ نفر'), findsOneWidget);
      final ali = find.byKey(const Key('household-p1'));
      final reza = find.byKey(const Key('household-p2'));
      for (final name in ['علی', 'سارا', 'نیکا']) {
        expect(_inside(ali, name), findsOneWidget, reason: name);
      }
      expect(_inside(reza, 'رضا'), findsOneWidget);
      expect(_inside(reza, 'عضو حذف‌شده'), findsOneWidget);
      expect(_inside(_row('p4'), 'ضریب ۰٫۵ • کودک'), findsOneWidget);
      expect(_inside(_row('p4'), 'بدون حساب'), findsOneWidget);
      expect(_inside(_row('p1'), 'ضریب ۱ • بزرگسال'), findsOneWidget);
      expect(_inside(_row('p1'), 'مدیر'), findsOneWidget);
      expect(_inside(_row('p1'), 'تو'), findsOneWidget);
      expect(_inside(_row('p2'), 'مدیر'), findsNothing);
      // The bearer is at the top of the household.
      expect(
        tester.getTopLeft(_row('p1')).dy,
        lessThan(tester.getTopLeft(_row('p4')).dy),
      );
    });

    testWidgets('an admin edits another member: weight and role', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'PATCH'
            ? jsonBody(200, personJson('p2', role: 'admin'))
            : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await _personMenu(tester, 'p2');
      await tapVisible(tester, find.text('ویرایش'));

      expect(find.text('ویرایش رضا'), findsOneWidget);
      expect(find.text('نام'), findsNothing);
      // Reza pays their own share: nothing an admin could pick.
      expect(find.byKey(const Key('bearer-picker')), findsNothing);
      expect(find.byKey(const Key('guardian-picker')), findsNothing);
      expect(find.byType(SwitchListTile), findsOneWidget);

      await tapVisible(tester, find.textContaining('خردسال'));
      await tapVisible(tester, find.byType(SwitchListTile));
      await tapVisible(tester, find.text('ذخیره'));

      expect(fakes.writes.single.path, '/v1/groups/g1/people/p2');
      expect(fakes.writes.single.body, {
        'weight_permille': 250,
        'role': 'admin',
      });
      expect(find.text('ویرایش رضا'), findsNothing);
    });

    testWidgets('an admin may only reset the bearer of another member', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'PATCH' ? jsonBody(200, personJson('p3')) : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await _personMenu(tester, 'p3');
      await tapVisible(tester, find.text('ویرایش'));

      expect(_offered(tester), ['p3']);
      await _pick(tester, 'bearer-picker', 'خودش');
      await tapVisible(tester, find.text('ذخیره'));
      expect(fakes.writes.single.body, {'bearer_person_id': 'p3'});
    });

    testWidgets('a member changes only who pays their own share', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'PATCH' ? jsonBody(200, personJson('p2')) : null,
        groups: [groupJson(role: 'member', myPersonId: 'p2')],
        people: twoHouseholds(me: 'p2'),
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await _personMenu(tester, 'p2');
      expect(find.text('حذف از گروه'), findsNothing);
      await tapVisible(tester, find.text('ویرایش'));

      expect(find.text('نام'), findsNothing);
      expect(find.text('دلخواه'), findsNothing);
      expect(find.byKey(const Key('guardian-picker')), findsNothing);
      expect(find.byType(SwitchListTile), findsNothing);
      expect(_offered(tester), ['p1', 'p2']);

      await _pick(tester, 'bearer-picker', 'علی');
      await tapVisible(tester, find.text('ذخیره'));
      expect(fakes.writes.single.path, '/v1/groups/g1/people/p2');
      expect(fakes.writes.single.body, {'bearer_person_id': 'p1'});
    });

    testWidgets('a new payer is asked, and nobody moves until they accept', (
      tester,
    ) async {
      final child = personJson(
        'p6',
        name: 'آرش',
        kind: 'dependent',
        bearer: 'p2',
        guardian: 'p2',
      );
      late final GroupsFakes fakes;
      fakes = GroupsFakes(
        (r) {
          if (r.method != 'PATCH') return null;
          // The answer keeps the old payer and carries the request.
          final me = _asked(personJson('p2', name: 'رضا', isMe: true), 'p1');
          fakes.people = [
            for (final p in twoHouseholds(me: 'p2'))
              if (p['id'] == 'p2') me else p,
            child,
          ];
          return jsonBody(200, me);
        },
        groups: [groupJson(role: 'member', myPersonId: 'p2')],
        people: [...twoHouseholds(me: 'p2'), child],
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await _personMenu(tester, 'p2');
      await tapVisible(tester, find.text('ویرایش'));
      expect(find.textContaining('بعد از پذیرفتن'), findsNothing);
      await _pick(tester, 'bearer-picker', 'علی');
      expect(
        find.text(
          'علی بعد از پذیرفتن، دورهمی‌هایت را با هزینه‌ها و گفتگوهایشان می‌بیند.',
        ),
        findsOneWidget,
      );
      await tapVisible(tester, find.text('ذخیره'));

      expect(fakes.writes.single.body, {'bearer_person_id': 'p1'});
      expect(find.text('درخواست فرستاده شد؛ منتظر پاسخ علی'), findsOneWidget);
      for (final name in ['رضا', 'آرش']) {
        expect(
          _inside(find.byKey(const Key('household-p2')), name),
          findsOneWidget,
          reason: name,
        );
      }
      expect(
        find.descendant(
          of: _row('p2'),
          matching: find.textContaining('منتظر پاسخ علی، تا'),
        ),
        findsOneWidget,
      );
    });

    for (final fromSheet in [true, false]) {
      testWidgets('a request is cancelled, from the sheet: $fromSheet', (
        tester,
      ) async {
        late final GroupsFakes fakes;
        fakes = GroupsFakes(
          (r) {
            if (r.method != 'DELETE') return null;
            fakes.people = twoHouseholds(me: 'p2');
            return jsonBody(204, null);
          },
          groups: [groupJson(role: 'member', myPersonId: 'p2')],
          people: [
            for (final p in twoHouseholds(me: 'p2'))
              if (p['id'] == 'p2') _asked(p, 'p1') else p,
          ],
        );
        await openApp(tester, fakes);
        await openGroupScreen(tester);
        await _personMenu(tester, 'p2');
        if (fromSheet) {
          await tapVisible(tester, find.text('ویرایش'));
          // Once in the row behind the sheet, once in the sheet.
          expect(find.textContaining('منتظر پاسخ علی، تا'), findsNWidgets(2));
        }
        await tapVisible(tester, find.text('لغو درخواست'));

        expect(fakes.writes.single.method, 'DELETE');
        expect(fakes.writes.single.path, '/v1/groups/g1/bearer-requests/r1');
        expect(find.textContaining('منتظر پاسخ'), findsNothing);
      });
    }

    testWidgets('without a request there is nothing to cancel', (tester) async {
      final fakes = GroupsFakes((r) => null);
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await _personMenu(tester, 'p2');
      expect(find.text('لغو درخواست'), findsNothing);
      expect(find.textContaining('منتظر پاسخ'), findsNothing);
    });

    testWidgets('handing a dependent over sends a request', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'PATCH'
            ? jsonBody(
                200,
                _asked(
                  personJson(
                    'p4',
                    name: 'نیکا',
                    kind: 'dependent',
                    bearer: 'p1',
                    guardian: 'p1',
                  ),
                  'p2',
                  kind: 'guardian',
                ),
              )
            : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await _personMenu(tester, 'p4');
      await tapVisible(tester, find.text('ویرایش'));
      await _pick(tester, 'guardian-picker', 'رضا');
      expect(find.text('تا رضا نپذیرد، سرپرست عوض نمی‌شود.'), findsOneWidget);
      await tapVisible(tester, find.text('ذخیره'));
      expect(fakes.writes.single.body, {'guardian_person_id': 'p2'});
      expect(find.text('درخواست فرستاده شد؛ منتظر پاسخ رضا'), findsOneWidget);
    });

    for (final (status, code, message) in [
      (429, 'rate_limited', 'تلاش‌های زیاد'),
      (409, 'request_declined', 'این درخواست قبلاً رد شده است'),
    ]) {
      testWidgets('asking for a payer shows $code', (tester) async {
        final fakes = GroupsFakes(
          (r) => r.method == 'PATCH' ? errorBody(status, code) : null,
          groups: [groupJson(role: 'member', myPersonId: 'p2')],
          people: twoHouseholds(me: 'p2'),
        );
        await openApp(tester, fakes);
        await openGroupScreen(tester);
        await _personMenu(tester, 'p2');
        await tapVisible(tester, find.text('ویرایش'));
        await _pick(tester, 'bearer-picker', 'علی');
        await tapVisible(tester, find.text('ذخیره'));
        expect(find.textContaining(message), findsOneWidget);
        expect(find.text('ویرایش رضا'), findsOneWidget);
        expect(find.textContaining('درخواست فرستاده شد'), findsNothing);
      });
    }

    testWidgets('an admin adds a dependent for another guardian', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST'
            ? jsonBody(
                201,
                _asked(
                  personJson(
                    'p5',
                    name: 'آرش',
                    kind: 'dependent',
                    bearer: 'p1',
                    guardian: 'p1',
                  ),
                  'p2',
                  kind: 'guardian',
                ),
              )
            : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('افزودن فرد بدون حساب'));
      // Sara is paid for by the admin, so the server would refuse her.
      expect(_offered(tester, 'new-guardian-picker'), ['p1', 'p2']);
      await tester.enterText(fieldLabelled('نام'), 'آرش');
      await _pick(tester, 'new-guardian-picker', 'رضا');
      expect(find.text('تا رضا نپذیرد، سرپرست عوض نمی‌شود.'), findsOneWidget);
      await tapVisible(tester, find.text('افزودن'));

      expect(fakes.writes.single.path, '/v1/groups/g1/dependents');
      expect(fakes.writes.single.body, {
        'display_name': 'آرش',
        'weight_permille': 1000,
        'guardian_person_id': 'p2',
      });
      expect(
        find.text(
          'آرش فعلاً زیر نام تو اضافه شد؛ '
          'درخواست سرپرستی فرستاده شد و منتظر پاسخ رضا است',
        ),
        findsOneWidget,
      );
    });

    testWidgets('a member adds dependents only for themself', (tester) async {
      final fakes = GroupsFakes(
        (r) => null,
        groups: [groupJson(role: 'member', myPersonId: 'p2')],
        people: twoHouseholds(me: 'p2'),
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('افزودن فرد بدون حساب'));
      expect(find.byKey(const Key('new-guardian-picker')), findsNothing);
    });

    for (final (admin, offered) in [
      // An admin who is not the guardian cannot pick themself.
      (true, ['p2', 'p3']),
      // The guardian may hand over to any active member.
      (false, ['p1', 'p2', 'p3']),
    ]) {
      testWidgets('guardian options, admin: $admin', (tester) async {
        // The admin is Ali (p1); the child is guarded by Reza or by Ali.
        final guardian = admin ? 'p2' : 'p1';
        final fakes = GroupsFakes(
          (r) => r.method == 'PATCH'
              ? jsonBody(200, personJson('p4', kind: 'dependent'))
              : null,
          groups: [groupJson(role: admin ? 'admin' : 'member')],
          people: [
            for (final p in twoHouseholds())
              if (p['id'] == 'p4')
                {
                  ...p,
                  'guardian_person_id': guardian,
                  'bearer_person_id': guardian,
                }
              else
                p,
          ],
        );
        await openApp(tester, fakes);
        await openGroupScreen(tester);
        await _personMenu(tester, 'p4');
        await tapVisible(tester, find.text('ویرایش'));
        expect(_offered(tester, 'guardian-picker'), offered);

        await _pick(tester, 'guardian-picker', 'سارا');
        expect(find.byKey(const Key('bearer-picker')), findsNothing);
        await tapVisible(tester, find.text('ذخیره'));
        // Sara's payer takes over on accept: none is sent.
        expect(fakes.writes.single.body, {'guardian_person_id': 'p3'});
      });
    }

    // No payer is offered or sent with a hand-over.
    for (final (title, guardians, offered, sent) in [
      (
        'to a member who pays for themself sends no bearer',
        ['رضا'],
        null,
        {'guardian_person_id': 'p2'},
      ),
      (
        'to a member with the same payer sends no bearer',
        ['سارا'],
        null,
        {'guardian_person_id': 'p3'},
      ),
      ('undone sends nothing', ['رضا', 'علی'], 'p1', null),
    ]) {
      testWidgets('a guardian change $title', (tester) async {
        final fakes = GroupsFakes(
          (r) => r.method == 'PATCH'
              ? jsonBody(200, personJson('p4', kind: 'dependent'))
              : null,
        );
        await openApp(tester, fakes);
        await openGroupScreen(tester);
        await _personMenu(tester, 'p4');
        await tapVisible(tester, find.text('ویرایش'));
        expect(_offered(tester), ['p1']);

        for (final guardian in guardians) {
          await _pick(tester, 'guardian-picker', guardian);
        }
        if (offered == null) {
          expect(find.byKey(const Key('bearer-picker')), findsNothing);
        } else {
          expect(_offered(tester), [offered]);
        }
        await tapVisible(tester, find.text('ذخیره'));

        expect([for (final w in fakes.writes) w.body], [?sent]);
      });
    }

    testWidgets('a member edits only the dependents they guard', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'PATCH'
            ? jsonBody(200, personJson('p4', kind: 'dependent'))
            : null,
        groups: [groupJson(role: 'member', myPersonId: 'p2')],
        people: [
          ...twoHouseholds(me: 'p2'),
          personJson(
            'p6',
            name: 'آرش',
            kind: 'dependent',
            bearer: 'p2',
            guardian: 'p2',
          ),
        ],
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);

      // No admin controls, and no menu on anyone else's row.
      expect(find.byTooltip('تغییر نام گروه'), findsNothing);
      expect(find.text('دعوت'), findsNothing);
      for (final id in ['p1', 'p3', 'p4']) {
        expect(
          find.descendant(of: _row(id), matching: find.byType(IconButton)),
          findsNothing,
          reason: id,
        );
      }

      await _personMenu(tester, 'p6');
      await tapVisible(tester, find.text('ویرایش'));
      expect(find.text('نام'), findsOneWidget);
      expect(find.byKey(const Key('bearer-picker')), findsOneWidget);
      // The guardian may hand over, to anyone.
      expect(_offered(tester, 'guardian-picker'), ['p1', 'p2', 'p3']);
      expect(find.byType(SwitchListTile), findsNothing);

      await tester.enterText(fieldLabelled('نام'), 'آرشا');
      await tapVisible(tester, find.text('دلخواه'));
      await tester.enterText(
        fieldLabelled('ضریب دلخواه (در هزار، ۱ تا ۱۰۰۰)'),
        '۲۰۰۰',
      );
      await tapVisible(tester, find.text('ذخیره'));
      expect(find.text('عددی از ۱ تا ۱۰۰۰ بنویس'), findsOneWidget);
      expect(fakes.writes, isEmpty);
      await tester.enterText(
        fieldLabelled('ضریب دلخواه (در هزار، ۱ تا ۱۰۰۰)'),
        '۴۰۰',
      );
      await tapVisible(tester, find.text('ذخیره'));
      expect(fakes.writes.single.body, {
        'display_name': 'آرشا',
        'weight_permille': 400,
      });
    });

    for (final (status, code, message) in [
      (409, 'bearer_chain', 'پرداخت‌کننده باید عضوی باشد'),
      (409, 'last_admin', 'اول یک نفر دیگر را مدیر کن'),
      (
        403,
        'bearer_not_allowed',
        'فقط خود عضو می‌تواند پرداخت‌کننده سهمش را عوض کند.',
      ),
      (403, 'guardian_not_allowed', 'مدیر گروه نمی‌تواند خودش را سرپرست کند.'),
    ]) {
      testWidgets('edit keeps the sheet open on $code', (tester) async {
        final fakes = GroupsFakes(
          (r) => r.method == 'PATCH' ? errorBody(status, code) : null,
        );
        await openApp(tester, fakes);
        await openGroupScreen(tester);
        await _personMenu(tester, 'p1');
        await tapVisible(tester, find.text('ویرایش'));
        await tapVisible(tester, find.byType(SwitchListTile));
        await tapVisible(tester, find.text('ذخیره'));
        expect(find.textContaining(message), findsOneWidget);
        expect(find.text('ویرایش علی'), findsOneWidget);
      });
    }

    testWidgets('adds a dependent', (tester) async {
      late final GroupsFakes fakes;
      fakes = GroupsFakes((r) {
        if (r.method != 'POST') return null;
        final child = personJson(
          'p7',
          name: 'مانی',
          kind: 'dependent',
          weight: 500,
          bearer: 'p1',
          guardian: 'p1',
        );
        fakes.people = [...fakes.people, child];
        return jsonBody(201, child);
      });
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('افزودن فرد بدون حساب'));
      await tester.enterText(fieldLabelled('نام'), 'مانی');
      await tapVisible(tester, find.textContaining('کودک ۰٫۵'));
      await tapVisible(tester, find.text('افزودن'));

      expect(fakes.writes.single.path, '/v1/groups/g1/dependents');
      expect(fakes.writes.single.body, {
        'display_name': 'مانی',
        'weight_permille': 500,
      });
      expect(
        _inside(find.byKey(const Key('household-p1')), 'مانی'),
        findsOneWidget,
      );
    });

    testWidgets('removes a person after a confirmation', (tester) async {
      late final GroupsFakes fakes;
      fakes = GroupsFakes((r) {
        if (r.method != 'DELETE') return null;
        fakes.people = [
          for (final p in fakes.people)
            if (p['id'] != 'p2') p,
        ];
        return jsonBody(204, null);
      });
      await openApp(tester, fakes);
      await openGroupScreen(tester);

      await _personMenu(tester, 'p2');
      await tapVisible(tester, find.text('حذف از گروه'));
      expect(find.text('«رضا» از گروه حذف شود؟'), findsOneWidget);
      await tapVisible(tester, find.text('انصراف'));
      expect(fakes.writes, isEmpty);

      await _personMenu(tester, 'p2');
      await tapVisible(tester, find.text('حذف از گروه'));
      await tapVisible(tester, find.byType(FilledButton).last);
      expect(fakes.writes.single.path, '/v1/groups/g1/people/p2');
      expect(_row('p2'), findsNothing);
    });

    testWidgets('leaving the only group leads to the start screen', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? jsonBody(204, null) : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('ترک گروه'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'ترک گروه'));
      expect(fakes.writes.single.path, '/v1/groups/g1/leave');
      expect(find.text(_start), findsOneWidget);
    });

    testWidgets('leaving one of two groups opens the other', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? jsonBody(204, null) : null,
        groups: [groupJson(), groupJson(id: 'g2', name: 'همکاران')],
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('ترک گروه'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'ترک گروه'));
      expect(_title(tester), 'همکاران');
      expect(fakes.kv.data[SessionStore.lastGroupIdKey], 'g2');
    });

    testWidgets('leaving with an open balance is explained and the group stays', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? errorBody(409, 'open_balance') : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('ترک گروه'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'ترک گروه'));

      expect(fakes.writes.single.path, '/v1/groups/g1/leave');
      expect(
        find.text('حساب هنوز باز است (بدهی، طلب، سپرده یا پرداخت تأییدنشده)؛ اول باید تسویه شود'),
        findsOneWidget,
      );
      expect(find.text(_start), findsNothing);
      // Still on the group screen.
      expect(find.widgetWithText(TextButton, 'ترک گروه'), findsOneWidget);
    });

    testWidgets('the custodian cannot leave while the fund holds money', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? errorBody(409, 'custodian_has_cash') : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('ترک گروه'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'ترک گروه'));

      expect(
        find.text('تا وقتی صندوق پول دارد، صندوق‌دار نمی‌تواند گروه را ترک کند یا از گروه حذف شود'),
        findsOneWidget,
      );
      expect(find.text(_start), findsNothing);
    });

    testWidgets('removing a member with an open balance is refused and explained', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'DELETE' ? errorBody(409, 'open_balance') : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await _personMenu(tester, 'p2');
      await tapVisible(tester, find.text('حذف از گروه'));
      await tapVisible(tester, find.byType(FilledButton).last);

      expect(fakes.writes.single.path, '/v1/groups/g1/people/p2');
      expect(
        find.text('حساب هنوز باز است (بدهی، طلب، سپرده یا پرداخت تأییدنشده)؛ اول باید تسویه شود'),
        findsOneWidget,
      );
      expect(_row('p2'), findsOneWidget);
    });

    testWidgets('the last admin is told to promote someone first', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? errorBody(409, 'last_admin') : null,
      );
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('ترک گروه'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'ترک گروه'));
      expect(find.textContaining('اول یک نفر دیگر را مدیر کن'), findsOneWidget);
      expect(_row('p1'), findsOneWidget);
    });

    testWidgets('an admin renames the group and picks the custodian', (
      tester,
    ) async {
      late final GroupsFakes fakes;
      fakes = GroupsFakes((r) {
        if (r.method != 'PATCH') return null;
        final updated = {
          ...fakes.groups.single,
          ...r.body! as Map<String, Object?>,
        };
        fakes.groups = [updated];
        return jsonBody(200, updated);
      });
      await openApp(tester, fakes);
      await openGroupScreen(tester);

      await tapVisible(tester, find.byTooltip('تغییر نام گروه'));
      await tester.enterText(find.byType(TextFormField), 'کوه تازه');
      await tapVisible(tester, find.text('ذخیره'));
      expect(fakes.writes.single.body, {'name': 'کوه تازه'});
      expect(find.text('کوه تازه'), findsOneWidget);

      await tapVisible(tester, find.text('صندوق‌دار'));
      // Members only: the child cannot hold the fund.
      expect(
        _inside(find.byType(SimpleDialog), 'نیکا'),
        findsNothing,
      );
      await tester.tap(_inside(find.byType(SimpleDialog), 'رضا'));
      await tester.pumpAndSettle();
      expect(fakes.writes.last.body, {'custodian_person_id': 'p2'});

      await tapVisible(tester, find.text('صندوق‌دار'));
      await tester.tap(_inside(find.byType(SimpleDialog), 'هیچ‌کس'));
      await tester.pumpAndSettle();
      expect(fakes.writes.last.body, {'custodian_person_id': null});
    });

    testWidgets('being removed meanwhile leaves the screen', (tester) async {
      var gone = false;
      final fakes = GroupsFakes((r) {
        if (gone && r.path.startsWith('/v1/groups/g1')) {
          return errorBody(404, 'not_found');
        }
        return null;
      });
      await openApp(tester, fakes);
      gone = true;
      fakes.groups = [];
      await openGroupScreen(tester);
      expect(find.text(_start), findsOneWidget);
    });
  });

  group('invites', () {
    Future<void> openInvites(WidgetTester tester, GroupsFakes fakes) async {
      await openApp(tester, fakes);
      await openGroupScreen(tester);
      await tapVisible(tester, find.text('دعوت'));
    }

    testWidgets('creates a code, shows it once, copies and shares it', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST'
            ? jsonBody(201, {...inviteJson(), 'code': 'ABCDE-FGHJK'})
            : null,
      );
      await openInvites(tester, fakes);
      expect(find.byKey(const Key('invite-code')), findsNothing);

      await tester.enterText(
        fieldLabelled('تعداد دفعات استفاده (۱ تا ۵۰)'),
        '۵۱',
      );
      await tapVisible(tester, find.text('ساخت کد'));
      expect(find.text('عددی از ۱ تا ۵۰ بنویس'), findsOneWidget);
      expect(fakes.writes, isEmpty);

      await tester.enterText(
        fieldLabelled('تعداد دفعات استفاده (۱ تا ۵۰)'),
        '۵',
      );
      await tapVisible(tester, find.text('ساخت کد'));
      expect(fakes.writes.single.body, {'max_uses': 5});
      expect(find.text('ABCDE-FGHJK'), findsOneWidget);

      await tapVisible(tester, find.text('کپی کد'));
      expect(fakes.copied, ['ABCDE-FGHJK']);
      await tapVisible(tester, find.text('هم‌رسانی'));
      final text = fakes.shared.single;
      expect(text, contains('رفقای کوه'));
      expect(text, contains('ABCDE-FGHJK'));
      expect(text, isNot(contains('http')));

      // The creation card is gone after leaving the screen.
      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('دعوت'));
      expect(find.byKey(const Key('invite-code')), findsNothing);
    });

    /// The invite list holds [list] and creating one adds `i1`.
    GroupsFakes codes(
      List<Map<String, Object?>> list, {
      MemoryKeyValueStore? kv,
    }) => GroupsFakes(kv: kv, (r) {
      if (r.path == '/v1/groups/g1/invites') {
        if (r.method == 'GET') return jsonBody(200, [...list]);
        list.add(inviteJson());
        return jsonBody(201, {...inviteJson(), 'code': 'ABCDEFGHJK'});
      }
      if (r.method == 'DELETE') {
        list.removeWhere((i) => r.path.endsWith('/${i['id']}'));
        return jsonBody(204, null);
      }
      return null;
    });

    Finder inCard(String id, Finder matching) => find.descendant(
      of: find.byKey(Key('invite-$id')),
      matching: matching,
    );

    testWidgets('the creating phone shows an active code again', (
      tester,
    ) async {
      final fakes = codes([inviteJson(id: 'other')]);
      await openInvites(tester, fakes);
      await tapVisible(tester, find.text('ساخت کد'));
      expect(find.textContaining('این گوشی یک نسخه'), findsOneWidget);

      await tester.tap(find.byType(BackButton));
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('دعوت'));

      final code = inCard('i1', find.text('ABCDE-FGHJK'));
      expect(code, findsOneWidget);
      final text = tester.widget<Text>(code);
      expect(text.textDirection, TextDirection.ltr);
      expect(text.style!.fontFamily, 'monospace');
      await tapVisible(tester, inCard('i1', find.text('کپی کد')));
      expect(fakes.copied, ['ABCDE-FGHJK']);
      await tapVisible(tester, inCard('i1', find.text('هم‌رسانی')));
      expect(fakes.shared.single, contains('رفقای کوه'));
      final isolate = String.fromCharCode(0x2066);
      final end = String.fromCharCode(0x2069);
      expect(fakes.shared.single, contains('${isolate}ABCDE-FGHJK$end'));

      // Created on another phone.
      expect(inCard('other', find.textContaining('فقط روی گوشی')), findsOne);
      expect(inCard('other', find.text('کپی کد')), findsNothing);
    });

    testWidgets('revoking forgets the code', (tester) async {
      final fakes = codes([]);
      await openInvites(tester, fakes);
      await tapVisible(tester, find.text('ساخت کد'));
      expect(fakes.kv.data[SessionStore.inviteCodesKey], contains('i1'));

      await tapVisible(tester, inCard('i1', find.text('لغو دعوت')));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'لغو دعوت'));
      expect(fakes.kv.data[SessionStore.inviteCodesKey], isNull);
    });

    testWidgets('a code is shown even when storage fails', (tester) async {
      final fakes = codes(
        [],
        kv: _NoInviteStorage({SessionStore.refreshTokenKey: 'odr1_stored'}),
      );
      await openInvites(tester, fakes);
      await tapVisible(tester, find.text('ساخت کد'));
      expect(find.byKey(const Key('invite-code')), findsOneWidget);
      expect(find.textContaining('ذخیره نشد'), findsOneWidget);
      expect(find.byKey(const Key('invite-i1')), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a failed list load keeps the stored codes', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.path == '/v1/groups/g1/invites'
            ? errorBody(503, 'unavailable')
            : null,
      );
      const stored = '{"i1":{"group_id":"g1","code":"ABCDEFGHJK"}}';
      fakes.kv.data[SessionStore.inviteCodesKey] = stored;
      await openInvites(tester, fakes);
      expect(fakes.kv.data[SessionStore.inviteCodesKey], stored);
    });

    testWidgets('a loaded list prunes only this group', (tester) async {
      final fakes = codes([]);
      fakes.kv.data[SessionStore.inviteCodesKey] =
          '{"gone":{"group_id":"g1","code":"ABCDEFGHJK"},'
          '"else":{"group_id":"g2","code":"ABCDEFGHJM"}}';
      await openInvites(tester, fakes);
      expect(
        fakes.kv.data[SessionStore.inviteCodesKey],
        '{"else":{"group_id":"g2","code":"ABCDEFGHJM"}}',
      );
    });

    testWidgets('a phone invite always shows the neutral message', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? jsonBody(202, null) : null,
      );
      await openInvites(tester, fakes);
      expect(find.text(_neutral), findsNothing);
      await tester.enterText(
        fieldLabelled('شماره‌ها (هر خط یکی، یا با ویرگول جدا کن)'),
        '۰۹۱۲۱۱۱۲۲۳۳',
      );
      await tapVisible(tester, find.text('ارسال دعوت'));
      expect(fakes.writes.single.body, {'phone': '09121112233'});
      expect(find.text(_neutral), findsOneWidget);
      expect(find.text('۱ دعوت ثبت شد'), findsOneWidget);
    });

    testWidgets('several numbers are sent one by one; a bad one is counted', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? jsonBody(202, null) : null,
      );
      await openInvites(tester, fakes);
      await tester.enterText(
        fieldLabelled('شماره‌ها (هر خط یکی، یا با ویرگول جدا کن)'),
        '۰۹۱۲۱۱۱۲۲۳۳، 09123334455 abc\n09125556677,09121112233',
      );
      await tapVisible(tester, find.text('ارسال دعوت'));
      expect([for (final w in fakes.writes) (w.body as Map)['phone']], [
        '09121112233',
        '09123334455',
        '09125556677',
      ]);
      expect(find.text('۳ دعوت ثبت شد، ۱ شماره نادرست'), findsOneWidget);
      expect(find.text(_neutral), findsOneWidget);
    });

    testWidgets('only bad numbers send nothing', (tester) async {
      final fakes = GroupsFakes(
        (r) => r.method == 'POST' ? jsonBody(202, null) : null,
      );
      await openInvites(tester, fakes);
      await tester.enterText(
        fieldLabelled('شماره‌ها (هر خط یکی، یا با ویرگول جدا کن)'),
        'abc 12',
      );
      await tapVisible(tester, find.text('ارسال دعوت'));
      expect(fakes.writes, isEmpty);
      expect(find.text('شمارهٔ درستی پیدا نشد'), findsOneWidget);
    });

    testWidgets('a rate limit stops the run and keeps the rest', (
      tester,
    ) async {
      var posts = 0;
      final fakes = GroupsFakes((r) {
        if (r.method != 'POST') return null;
        return ++posts <= 2
            ? jsonBody(202, null)
            : errorBody(429, 'rate_limited');
      });
      await openInvites(tester, fakes);
      await tester.enterText(
        fieldLabelled('شماره‌ها (هر خط یکی، یا با ویرگول جدا کن)'),
        '09121111111\n09122222222\n09123333333\n09124444444',
      );
      await tapVisible(tester, find.text('ارسال دعوت'));
      // Two went through, the third was refused, the fourth was never tried.
      expect(fakes.writes, hasLength(3));
      expect(find.text('۲ دعوت ثبت شد؛ بقیه فرستاده نشد'), findsOneWidget);
      expect(find.textContaining('تلاش‌های زیاد'), findsOneWidget);
      expect(
        tester
            .widget<TextFormField>(find.byType(TextFormField).last)
            .controller!
            .text,
        '09123333333\n09124444444',
      );
    });

    testWidgets('lists and revokes active invites', (tester) async {
      var revoked = false;
      final fakes = GroupsFakes((r) {
        if (r.method == 'DELETE') {
          revoked = true;
          return jsonBody(204, null);
        }
        if (r.method == 'GET' && r.path == '/v1/groups/g1/invites') {
          return jsonBody(200, [if (!revoked) inviteJson(uses: 2)]);
        }
        return null;
      });
      await openInvites(tester, fakes);
      expect(find.textContaining('۲ از ۱۰ بار استفاده شده'), findsOneWidget);
      await tapVisible(tester, find.text('لغو دعوت'));
      await tapVisible(tester, find.widgetWithText(FilledButton, 'لغو دعوت'));
      expect(fakes.writes.single.path, '/v1/groups/g1/invites/i1');
      expect(find.text('دعوت فعالی نیست'), findsOneWidget);
    });
  });
}
