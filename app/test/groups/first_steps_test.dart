import 'package:dongino/groups/group_providers.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/groups.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _start = 'شروع با گروه';
const _shell = 'دورهمی جدید';

Map<String, Object?> _myInvite(String id, String group) =>
    myInviteJson(id: id, group: group);

/// A signed-out phone. Logging in is refused, signing up works and the new
/// account has [invites] waiting; accepting one makes its group appear.
///
/// [refuse] names invites whose acceptance fails with `invalid_invite`.
class _SignUp {
  _SignUp(List<Map<String, Object?>> invites, {Set<String> refuse = const {}}) {
    fakes = GroupsFakes(
      (r) {
        if (r.path == '/v1/auth/login') {
          return errorBody(401, 'invalid_credentials');
        }
        if (r.path == '/v1/auth/signup') {
          return jsonBody(201, {
            'tokens': tokensJson(),
            'user': meJson(email: null),
          });
        }
        final accept = RegExp(r'^/v1/me/invites/(\w+)/accept$').firstMatch(r.path);
        if (accept != null) {
          final id = accept.group(1)!;
          if (refuse.contains(id)) return errorBody(404, 'invalid_invite');
          final invite = fakes.invites.firstWhere((i) => i['id'] == id);
          final group = groupJson(
            id: 'g-$id',
            name: invite['group_name']! as String,
          );
          fakes.groups.add(group);
          fakes.invites.removeWhere((i) => i['id'] == id);
          return jsonBody(200, group);
        }
        return null;
      },
      groups: [],
      invites: invites,
      kv: MemoryKeyValueStore(),
    );
  }

  late final GroupsFakes fakes;

  Future<void> run(WidgetTester tester) async {
    await openApp(tester, fakes);
    await tester.enterText(find.byType(EditableText).at(0), '09121234567');
    await tester.enterText(find.byType(EditableText).at(1), 'password-one');
    await tester.tap(find.text('ادامه'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('ساخت حساب با این شماره'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(EditableText).at(1), 'Sara');
    await tester.enterText(find.byType(EditableText).at(3), 'password-one');
    await tester.ensureVisible(find.text('ساخت حساب').last);
    await tester.tap(find.text('ساخت حساب').last);
    await tester.pumpAndSettle();
  }

  List<String> get accepted => [
    for (final w in fakes.writes)
      if (w.path.endsWith('/accept')) w.path,
  ];
}

void main() {
  setUpAll(loadAppFonts);

  group('after sign-up, waiting phone invites are accepted', () {
    testWidgets('none: the start page', (tester) async {
      final flow = _SignUp([]);
      await flow.run(tester);
      expect(flow.accepted, isEmpty);
      expect(find.text(_start), findsOneWidget);
      expect(find.textContaining('پیوستی'), findsNothing);
    });

    testWidgets('one: joined, selected, events and a note', (tester) async {
      final flow = _SignUp([_myInvite('m1', 'سفر شمال')]);
      await flow.run(tester);
      expect(flow.accepted, ['/v1/me/invites/m1/accept']);
      expect(find.text(_shell), findsOneWidget);
      expect(find.text(_start), findsNothing);
      expect(containerOf(tester).read(currentGroupProvider)!.id, 'g-m1');
      expect(find.text('به گروه «سفر شمال» پیوستی'), findsOneWidget);
      expect(containerOf(tester).read(groupsControllerProvider).invites, isEmpty);
    });

    testWidgets('two: both joined, the first one is selected', (tester) async {
      final flow = _SignUp([
        _myInvite('m1', 'سفر شمال'),
        _myInvite('m2', 'همکاران'),
      ]);
      await flow.run(tester);
      expect(flow.accepted, [
        '/v1/me/invites/m1/accept',
        '/v1/me/invites/m2/accept',
      ]);
      final groups = containerOf(tester).read(groupsControllerProvider);
      expect(groups.groups!.map((g) => g.id), unorderedEquals(['g-m1', 'g-m2']));
      expect(groups.current!.id, 'g-m1');
      expect(find.text(_shell), findsOneWidget);
      expect(find.text('به گروه «سفر شمال» پیوستی'), findsOneWidget);
    });

    testWidgets('an error on the second stops there and says what happened', (
      tester,
    ) async {
      final flow = _SignUp([
        _myInvite('m1', 'سفر شمال'),
        _myInvite('m2', 'همکاران'),
        _myInvite('m3', 'خانواده'),
      ], refuse: {'m2'});
      await flow.run(tester);
      // The third is never tried.
      expect(flow.accepted, [
        '/v1/me/invites/m1/accept',
        '/v1/me/invites/m2/accept',
      ]);
      expect(containerOf(tester).read(currentGroupProvider)!.id, 'g-m1');
      expect(find.text(_shell), findsOneWidget);
      expect(find.textContaining('به گروه «سفر شمال» پیوستی'), findsOneWidget);
      expect(
        find.textContaining('دعوت «همکاران» پذیرفته نشد'),
        findsOneWidget,
      );
    });

    testWidgets('an error on the first leaves the start page with the reason', (
      tester,
    ) async {
      final flow = _SignUp([
        _myInvite('m1', 'سفر شمال'),
        _myInvite('m2', 'همکاران'),
      ], refuse: {'m1'});
      await flow.run(tester);
      expect(flow.accepted, ['/v1/me/invites/m1/accept']);
      expect(find.text(_start), findsOneWidget);
      expect(
        find.textContaining('دعوت «سفر شمال» پذیرفته نشد'),
        findsOneWidget,
      );
    });

    testWidgets('signing in to an existing account accepts nothing', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => r.path == '/v1/auth/login'
            ? jsonBody(200, {'tokens': tokensJson(), 'user': meJson()})
            : null,
        groups: [],
        invites: [_myInvite('m1', 'سفر شمال')],
        kv: MemoryKeyValueStore(),
      );
      await openApp(tester, fakes);
      await tester.enterText(find.byType(EditableText).at(0), '09121234567');
      await tester.enterText(find.byType(EditableText).at(1), 'password-one');
      await tester.tap(find.text('ادامه'));
      await tester.pumpAndSettle();
      expect(find.text(_start), findsOneWidget);
      expect(
        fakes.writes.where((w) => w.path.endsWith('/accept')),
        isEmpty,
      );
      expect(find.text('سفر شمال'), findsOneWidget); // still waiting
    });
  });

  group('start screen', () {
    testWidgets('invites, then the code button, then new group', (
      tester,
    ) async {
      final fakes = GroupsFakes(
        (r) => null,
        groups: [],
        invites: [_myInvite('m1', 'سفر شمال')],
      );
      await openApp(tester, fakes);
      expect(find.text(_start), findsOneWidget);

      double top(Finder f) => tester.getTopLeft(f).dy;
      final invite = find.text('سفر شمال');
      final code = find.text('کد دعوت دارم');
      final intro = find.textContaining('اگر دوستت گروه ساخته');
      final create = find.text('ساخت گروه جدید');
      for (final f in [invite, code, intro, create]) {
        expect(f, findsOneWidget);
      }
      expect(top(invite), lessThan(top(code)));
      expect(top(code), lessThan(top(create)));
      expect(top(intro), lessThan(top(create)));

      // Large filled for the code, outlined for the new group.
      expect(
        find.ancestor(of: code, matching: find.byWidgetPredicate((w) => w is FilledButton)),
        findsOneWidget,
      );
      expect(
        find.ancestor(of: create, matching: find.byWidgetPredicate((w) => w is OutlinedButton)),
        findsOneWidget,
      );
      expect(tester.getSize(find.ancestor(of: code, matching: find.byWidgetPredicate((w) => w is FilledButton))).height,
          greaterThanOrEqualTo(56));
      // The create form is not shown inline.
      expect(find.byType(TextFormField), findsNothing);
      expect(find.text('پیوستن با کد دعوت'), findsNothing);
    });

    testWidgets('without invites the code button leads the page', (
      tester,
    ) async {
      await openApp(tester, GroupsFakes((r) => null, groups: []));
      expect(find.text('کد دعوت دارم'), findsOneWidget);
      expect(find.text('ساخت گروه جدید'), findsOneWidget);
      expect(
        tester.getTopLeft(find.text('کد دعوت دارم')).dy,
        lessThan(tester.getTopLeft(find.text('ساخت گروه جدید')).dy),
      );
    });
  });
}
