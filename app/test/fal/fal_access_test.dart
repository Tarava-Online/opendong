import 'dart:async';

import 'package:dio/dio.dart';
import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/group_models.dart';
import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/billing/billing_api.dart';
import 'package:dongino/billing/billing_providers.dart';
import 'package:dongino/billing/gift_api.dart';
import 'package:dongino/billing/gift_providers.dart';
import 'package:dongino/features/fal/fal_access.dart';
import 'package:dongino/features/fal/fal_providers.dart';
import 'package:dongino/features/fal/fal_store.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/gifts.dart';

const _notEnforced = Entitlements(loaded: true);
const _noChat = Entitlements(loaded: true, enforced: true);
const _chat = Entitlements(loaded: true, enforced: true, chatActive: true);
const _unknown = Entitlements();

GroupGiftState _running() =>
    GroupGiftState.fromJson(giftStateJson(gift: giftJson()));
GroupGiftState _ended() => GroupGiftState.fromJson(
  giftStateJson(gift: giftJson(active: false)),
);

void main() {
  group('judgeFalAccess', () {
    test('open when the server does not enforce entitlements', () {
      expect(
        judgeFalAccess(entitlements: _notEnforced, gift: const GroupGiftState()),
        FalAccess.open,
      );
      expect(judgeFalAccess(entitlements: _notEnforced, gift: null), FalAccess.open);
    });

    test('open when the account has the chat', () {
      expect(judgeFalAccess(entitlements: _chat, gift: null), FalAccess.open);
    });

    test('open when the group has a running gift', () {
      expect(judgeFalAccess(entitlements: _noChat, gift: _running()), FalAccess.open);
      // Also before the entitlements are known.
      expect(judgeFalAccess(entitlements: _unknown, gift: _running()), FalAccess.open);
    });

    test('locked when nothing opens it and both are known', () {
      expect(
        judgeFalAccess(entitlements: _noChat, gift: const GroupGiftState()),
        FalAccess.locked,
      );
      expect(judgeFalAccess(entitlements: _noChat, gift: _ended()), FalAccess.locked);
    });

    test('unknown when the entitlements or the gift are not known', () {
      expect(judgeFalAccess(entitlements: _noChat, gift: null), isNull);
      expect(
        judgeFalAccess(entitlements: _unknown, gift: const GroupGiftState()),
        isNull,
      );
      expect(judgeFalAccess(entitlements: _unknown, gift: null), isNull);
    });
  });

  group('resolveFalAccess', () {
    test('a judgement wins over what was remembered', () {
      expect(resolveFalAccess(FalAccess.open, FalAccess.locked), FalAccess.open);
      expect(resolveFalAccess(FalAccess.locked, FalAccess.open), FalAccess.locked);
    });

    test('the last known state stands in when there is no judgement', () {
      expect(resolveFalAccess(null, FalAccess.locked), FalAccess.locked);
      expect(resolveFalAccess(null, FalAccess.open), FalAccess.open);
    });

    test('with nothing known it opens', () {
      expect(resolveFalAccess(null, null), FalAccess.open);
    });
  });

  group('falTwoColumns', () {
    test('a wide page at normal text size has two columns', () {
      expect(falTwoColumns(668, 1.0), isTrue);
      expect(falTwoColumns(520, 1.0), isTrue);
    });

    test('an upright phone is stacked', () {
      expect(falTwoColumns(296, 1.0), isFalse);
      expect(falTwoColumns(348, 1.0), isFalse);
      expect(falTwoColumns(519, 1.0), isFalse);
    });

    test('a large text scale is stacked, however wide', () {
      expect(falTwoColumns(348, 1.3), isFalse);
      expect(falTwoColumns(600, 1.3), isFalse);
    });
  });

  group('falAccessProvider', () {
    late MemoryKeyValueStore kv;
    var giftCalls = 0;

    setUp(() {
      kv = MemoryKeyValueStore();
      giftCalls = 0;
    });

    ProviderContainer container(
      Entitlements entitlements,
      Future<GroupGiftState> Function() gift, {
      Duration timeout = const Duration(seconds: 2),
    }) {
      final c = ProviderContainer(
        overrides: [
          entitlementsProvider.overrideWith(() => _FixedEntitlements(entitlements)),
          giftApiProvider.overrideWithValue(
            _FakeGiftApi(() {
              giftCalls++;
              return gift();
            }),
          ),
          currentGroupProvider.overrideWithValue(Group.fromJson(groupJson())),
          authControllerProvider.overrideWith(SignedInAuthController.new),
          secureKeyValueStoreProvider.overrideWithValue(kv),
          falGiftTimeoutProvider.overrideWithValue(timeout),
        ],
      );
      addTearDown(c.dispose);
      // The provider disposes itself without a listener.
      c.listen(falAccessProvider, (_, _) {});
      return c;
    }

    Future<FalAccess> access(ProviderContainer c) =>
        c.read(falAccessProvider.future);

    Future<FalAccess?> remembered() =>
        FalStore(kv).readAccess(testMe.id, 'g1');

    test('not enforced: open, and the gift is not even asked', () async {
      final c = container(_notEnforced, () async => const GroupGiftState());
      expect(await access(c), FalAccess.open);
      expect(giftCalls, 0);
      expect(await remembered(), FalAccess.open);
    });

    test('the chat bought: open without asking for the gift', () async {
      final c = container(_chat, () async => const GroupGiftState());
      expect(await access(c), FalAccess.open);
      expect(giftCalls, 0);
    });

    test('a running gift opens it', () async {
      final c = container(_noChat, () async => _running());
      expect(await access(c), FalAccess.open);
      expect(giftCalls, 1);
      expect(await remembered(), FalAccess.open);
    });

    test('no chat and no gift: locked, and remembered', () async {
      final c = container(_noChat, () async => const GroupGiftState());
      expect(await access(c), FalAccess.locked);
      expect(await remembered(), FalAccess.locked);
    });

    test('an ended gift does not open it', () async {
      final c = container(_noChat, () async => _ended());
      expect(await access(c), FalAccess.locked);
    });

    test('offline with no memory: open', () async {
      final c = container(
        _unknown,
        () async => throw const ApiException(ApiErrorCode.network),
      );
      expect(await access(c), FalAccess.open);
      expect(await remembered(), isNull);
    });

    test('offline: the last known state is used, open', () async {
      await FalStore(kv).writeAccess(testMe.id, 'g1', FalAccess.open);
      final c = container(
        _unknown,
        () async => throw const ApiException(ApiErrorCode.network),
      );
      expect(await access(c), FalAccess.open);
    });

    test('offline: the last known state is used, locked', () async {
      await FalStore(kv).writeAccess(testMe.id, 'g1', FalAccess.locked);
      final c = container(
        _unknown,
        () async => throw const ApiException(ApiErrorCode.network),
      );
      expect(await access(c), FalAccess.locked);
    });

    test('entitlements known but the gift unreadable: last state, not a guess',
        () async {
      await FalStore(kv).writeAccess(testMe.id, 'g1', FalAccess.open);
      final c = container(
        _noChat,
        () async => throw const ApiException(ApiErrorCode.network),
      );
      expect(await access(c), FalAccess.open);
      // The remembered state is not overwritten by a guess.
      expect(await remembered(), FalAccess.open);
    });

    test('what another account or group knew is not used', () async {
      await FalStore(kv).writeAccess('someone-else', 'g1', FalAccess.locked);
      await FalStore(kv).writeAccess(testMe.id, 'other-group', FalAccess.locked);
      final c = container(
        _unknown,
        () async => throw const ApiException(ApiErrorCode.network),
      );
      expect(await access(c), FalAccess.open);
    });

    test('a gift that does not answer in time counts as unreadable', () async {
      await FalStore(kv).writeAccess(testMe.id, 'g1', FalAccess.locked);
      final c = container(
        _unknown,
        () => Completer<GroupGiftState>().future,
        timeout: const Duration(milliseconds: 20),
      );
      expect(await access(c), FalAccess.locked);
    });
  });
}

/// The entitlements as they are, without a server.
class _FixedEntitlements extends EntitlementsController {
  _FixedEntitlements(this.value);

  final Entitlements value;

  @override
  Entitlements build() => value;

  @override
  Future<void> refresh() async {}
}

class _FakeGiftApi extends GiftApi {
  _FakeGiftApi(this._answer) : super(Dio());

  final Future<GroupGiftState> Function() _answer;

  @override
  Future<GroupGiftState> state(String groupId) => _answer();
}
