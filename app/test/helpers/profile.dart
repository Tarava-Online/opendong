import 'dart:convert';

import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/auth/session_store.dart';
import 'package:dongino/features/profile/platform_services.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';

import 'fakes.dart';
import 'test_app.dart';

/// A 1x1 transparent PNG.
final Uint8List tinyPng = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=',
);

/// Everything the profile area touches outside the Dart code.
class ProfileFakes {
  ProfileFakes(this.handler, {Map<String, Object?>? me}) : me = me ?? meJson() {
    adapter = FakeAdapter((r) {
      // The app start: the stored session loads the profile.
      if (r.method == 'GET' && r.path == '/v1/me') {
        return jsonBody(200, this.me);
      }
      return handler(r);
    });
  }

  final FakeHandler handler;

  /// What GET /v1/me answers.
  Map<String, Object?> me;
  late final FakeAdapter adapter;

  final kv = MemoryKeyValueStore({
    SessionStore.refreshTokenKey: 'odr1_stored',
  });

  /// Other groups than the one fixed group.
  GroupsController Function()? groups;

  XFile? photo;
  final pickedFrom = <PhotoSource>[];
  final discarded = <XFile>[];

  bool saveResult = true;
  final saved = <(String, Uint8List)>[];

  /// URLs the avatar was loaded from.
  final avatarUrls = <String>[];

  /// Avatar URLs that fail to load.
  final brokenUrls = <String>{};

  /// Requests other than the profile load.
  List<RecordedRequest> get calls => [
    for (final r in adapter.requests)
      if (!(r.method == 'GET' && r.path == '/v1/me')) r,
  ];

  List<Override> get overrides => [
    ...fakeBackendOverrides(adapter, kv: kv, groups: groups),
    pickPhotoProvider.overrideWithValue((source) async {
      pickedFrom.add(source);
      return photo;
    }),
    discardPhotoProvider.overrideWithValue((p) async => discarded.add(p)),
    saveFileProvider.overrideWithValue((name, bytes) async {
      saved.add((name, bytes));
      return saveResult;
    }),
    avatarImageProvider.overrideWithValue((url) {
      avatarUrls.add(url);
      return MemoryImage(
        brokenUrls.contains(url) ? Uint8List.fromList([0]) : tinyPng,
      );
    }),
  ];
}

/// Starts the whole app signed in and opens the profile tab.
Future<void> openProfile(WidgetTester tester, ProfileFakes fakes) async {
  await pumpApp(tester, overrides: fakes.overrides);
  await tester.tap(find.text('پروفایل'));
  await tester.pumpAndSettle();
}

/// Scrolls to [finder], taps it and lets the app settle.
Future<void> tapVisible(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pumpAndSettle();
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

ProviderContainer containerOf(WidgetTester tester) =>
    ProviderScope.containerOf(tester.element(find.byType(MaterialApp)));

AuthState authStateOf(WidgetTester tester) =>
    containerOf(tester).read(authControllerProvider);
