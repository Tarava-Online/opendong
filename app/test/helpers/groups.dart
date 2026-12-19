import 'package:dio/dio.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/groups/group_services.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';
import 'profile.dart';
import 'test_app.dart';

/// A person; a member bearing their own share unless told otherwise.
Map<String, Object?> personJson(
  String id, {
  String? name = 'کسی',
  String kind = 'member',
  String? role,
  int weight = 1000,
  String? bearer,
  String? guardian,
  bool isMe = false,
  String? avatarUrl,
}) => {
  'id': id,
  'kind': kind,
  'display_name': name,
  'avatar_url': avatarUrl,
  'role': kind == 'member' ? role ?? 'member' : null,
  'weight_permille': weight,
  'bearer_person_id': bearer ?? id,
  'guardian_person_id': guardian,
  'is_me': isMe,
  'joined_at': '2026-11-20T08:00:00Z',
};

/// Ali (p1) pays for Sara (p3) and the child Nika (p4, weight 500); Reza (p2)
/// pays for himself.
List<Map<String, Object?>> twoHouseholds({String me = 'p1'}) => [
  personJson('p1', name: 'علی', role: 'admin', isMe: me == 'p1'),
  personJson('p2', name: 'رضا', isMe: me == 'p2'),
  personJson('p3', name: 'سارا', bearer: 'p1', isMe: me == 'p3'),
  personJson(
    'p4',
    name: 'نیکا',
    kind: 'dependent',
    weight: 500,
    bearer: 'p1',
    guardian: 'p1',
  ),
];

Map<String, Object?> inviteJson({
  String id = 'i1',
  String kind = 'code',
  String? phone,
  int maxUses = 10,
  int uses = 0,
}) => {
  'id': id,
  'kind': kind,
  'phone': phone,
  'max_uses': maxUses,
  'uses': uses,
  'expires_at': '2026-12-02T08:00:00Z',
  'created_at': '2026-11-25T08:00:00Z',
};

Map<String, Object?> myInviteJson({
  String id = 'm1',
  String group = 'سفر شمال',
  String? by = 'رضا',
}) => {
  'id': id,
  'group_name': group,
  'invited_by': by,
  'expires_at': '2026-12-20T08:00:00Z',
};

typedef FakeResponse = ResponseBody? Function(RecordedRequest request);

/// The whole app, signed in. [handler] answers first; reads it leaves alone
/// are answered from the lists below.
class GroupsFakes {
  GroupsFakes(
    this.handler, {
    List<Map<String, Object?>>? groups,
    List<Map<String, Object?>>? invites,
    List<Map<String, Object?>>? people,
    String? lastGroupId,
    MemoryKeyValueStore? kv,
  }) : groups = groups ?? [groupJson()],
       invites = invites ?? [],
       people = people ?? twoHouseholds(),
       kv =
           kv ??
           MemoryKeyValueStore({
             SessionStore.refreshTokenKey: 'odr1_stored',
             SessionStore.lastGroupIdKey: ?lastGroupId,
           });

  /// Answers what [_default] does not; return null to fall back to it.
  final FakeResponse handler;

  /// What the read endpoints answer.
  List<Map<String, Object?>> groups;
  List<Map<String, Object?>> invites;
  List<Map<String, Object?>> people;

  /// The payer and guardian requests that wait for the caller.
  List<Map<String, Object?>> incoming = [];

  final MemoryKeyValueStore kv;
  late final FakeAdapter adapter = FakeAdapter(
    (r) => handler(r) ?? _default(r),
  );

  final shared = <String>[];
  final copied = <String>[];

  ResponseBody _default(RecordedRequest r) {
    if (r.method == 'GET') {
      if (r.path == '/v1/me') return jsonBody(200, meJson());
      if (r.path == '/v1/groups') return jsonBody(200, groups);
      if (r.path == '/v1/me/invites') return jsonBody(200, invites);
      for (final group in groups) {
        final base = '/v1/groups/${group['id']}';
        if (r.path == base) return jsonBody(200, group);
        if (r.path == '$base/people') return jsonBody(200, people);
        if (r.path == '$base/bearer-requests') {
          return jsonBody(200, {'incoming': incoming, 'outgoing': <Object>[]});
        }
        if (r.path == '$base/invites') return jsonBody(200, <Object>[]);
        if (r.path == '$base/events') return jsonBody(200, <Object>[]);
      }
    }
    return errorBody(500, 'unexpected ${r.method} ${r.path}');
  }

  /// Requests that change something.
  List<RecordedRequest> get writes => [
    for (final r in adapter.requests)
      if (r.method != 'GET') r,
  ];

  List<Override> get overrides => [
    ...fakeBackendOverrides(adapter, kv: kv, liveGroups: true),
    avatarImageProvider.overrideWithValue((url) => MemoryImage(tinyPng)),
    shareTextProvider.overrideWithValue((text) async => shared.add(text)),
    copyTextProvider.overrideWithValue((text) async => copied.add(text)),
  ];
}

Future<void> openApp(WidgetTester tester, GroupsFakes fakes) =>
    pumpApp(tester, overrides: fakes.overrides);

/// Opens the switcher menu in the events app bar.
Future<void> openSwitcher(WidgetTester tester) async {
  await tester.tap(find.byTooltip('تغییر گروه'));
  await tester.pumpAndSettle();
}

Future<void> openGroupScreen(WidgetTester tester) async {
  await tester.tap(find.byTooltip('صفحه گروه'));
  await tester.pumpAndSettle();
}

/// The text field under the label [label].
Finder fieldLabelled(String label) => find.descendant(
  of: find
      .ancestor(of: find.text(label), matching: find.byType(Column))
      .first,
  matching: find.byType(TextFormField),
);
