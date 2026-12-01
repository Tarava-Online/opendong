import 'package:dongino/auth/auth_providers.dart';
import 'package:dongino/groups/group_providers.dart';
import 'package:dongino/ledger/ledger_providers.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/ledger.dart';

class _NoGroupController extends GroupsController {
  @override
  GroupsState build() => const GroupsState(groups: []);

  @override
  Future<void> refresh() async {}

  @override
  Future<void> refreshInvites() async {}
}

ProviderContainer _container(FakeAdapter adapter, {bool group = true}) {
  final container = ProviderContainer(
    overrides: [
      ...fakeBackendOverrides(adapter, liveGroups: !group),
      authControllerProvider.overrideWith(SignedInAuthController.new),
      if (!group) groupsControllerProvider.overrideWith(_NoGroupController.new),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

FakeHandler _answers = (r) {
  final path = r.path;
  if (path.endsWith('/ledger/me')) return jsonBody(200, myBalanceJson());
  if (path.endsWith('/settlement')) return jsonBody(200, mySettlementJson());
  if (path.endsWith('/fund')) return jsonBody(200, fundJson());
  if (path.endsWith('/transfers')) return jsonBody(200, [transferJson()]);
  if (path.endsWith('/debts')) return jsonBody(200, [debtJson()]);
  if (path.endsWith('/ledger/me/entries')) {
    return jsonBody(200, [ledgerLineJson()]);
  }
  if (path.endsWith('/dong')) return jsonBody(200, eventDongJson());
  return jsonBody(404, {'error': 'not_found'});
};

void main() {
  test('each provider asks for the current group only', () async {
    final adapter = FakeAdapter(_answers);
    final container = _container(adapter);

    expect((await container.read(myBalanceProvider.future))?.balance, -150000);
    expect((await container.read(settlementProvider.future))?.transfers, hasLength(1));
    expect((await container.read(fundProvider.future))?.custodianPersonId, 'p2');
    expect((await container.read(pendingTransfersProvider.future))?.transfers, hasLength(1));
    expect((await container.read(debtsProvider.future))?.debts, hasLength(1));
    expect((await container.read(pendingDebtsProvider.future))?.debts, hasLength(1));
    expect((await container.read(myEntriesProvider.future))?.lines, hasLength(1));
    expect((await container.read(eventDongProvider('e1').future))?.total, 1000000);

    expect([for (final r in adapter.requests) r.path], [
      '/v1/groups/g1/ledger/me',
      '/v1/groups/g1/settlement',
      '/v1/groups/g1/fund',
      '/v1/groups/g1/transfers',
      '/v1/groups/g1/debts',
      '/v1/groups/g1/debts',
      '/v1/groups/g1/ledger/me/entries',
      '/v1/groups/g1/events/e1/dong',
    ]);
    expect(
      adapter.requests.firstWhere((r) => r.path.endsWith('/transfers')).uri.queryParameters,
      {'status': 'pending', 'limit': '$ledgerMaxPage'},
    );
  });

  test('without a group nothing is asked', () async {
    final adapter = FakeAdapter(_answers);
    final container = _container(adapter, group: false);

    expect(await container.read(myBalanceProvider.future), isNull);
    expect(await container.read(settlementProvider.future), isNull);
    expect(await container.read(fundProvider.future), isNull);
    expect(adapter.requests, isEmpty);
  });

  test('invalidating the ledger providers fetches again', () async {
    final adapter = FakeAdapter(_answers);
    final container = _container(adapter);
    final subscription = container.listen(myBalanceProvider, (_, _) {});
    addTearDown(subscription.close);

    await container.read(myBalanceProvider.future);
    for (final provider in ledgerProviders) {
      container.invalidate(provider);
    }
    await container.read(myBalanceProvider.future);

    expect(adapter.count('/v1/groups/g1/ledger/me'), 2);
  });
}
