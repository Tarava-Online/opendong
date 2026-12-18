import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/iraj_models.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import 'games_fixtures.dart';

const _base = '/v1/groups/g1/games';

void main() {
  test('home and rooms are read', () async {
    final adapter = FakeAdapter((r) {
      if (r.path == _base) {
        return jsonBody(200, {
          'can_open': true,
          'games': [
            {
              'game': 'chance',
              'levels': ['family'],
              'min_players': 1,
              'max_players': 30,
            },
          ],
        });
      }
      return jsonBody(200, {
        'rooms': [
          {
            'id': 'r1',
            'game': 'chance',
            'level': 'family',
            'status': 'lobby',
            'host_id': 'p1',
            'player_count': 2,
            'joined': false,
          },
        ],
      });
    });
    final api = GamesApi(fakeDio(adapter));
    final home = await api.home('g1');
    expect(home.canOpen, isTrue);
    expect(home.games.single.maxPlayers, 30);
    final rooms = await api.rooms('g1');
    expect(rooms.single.playerCount, 2);
  });

  test('fal_iraj of the catalog: open, locked, anything else unavailable', () {
    FalIrajState of(Object? v) => GamesHome.fromJson({
      'can_open': true,
      'games': <Object>[],
      'fal_iraj': ?v,
    }).falIraj;
    expect(of('open'), FalIrajState.open);
    expect(of('locked'), FalIrajState.locked);
    expect(of('unavailable'), FalIrajState.unavailable);
    expect(of('something-new'), FalIrajState.unavailable);
    expect(of(null), FalIrajState.unavailable); // an old server
    expect(of(true), FalIrajState.unavailable);
  });

  test('a room summary reads the mode when the server gives it', () {
    Map<String, Object?> json({Map<String, Object?>? extra}) => {
      'id': 'r1',
      'game': 'chance',
      'level': 'family',
      'status': 'lobby',
      'host_id': 'p1',
      'player_count': 2,
      'joined': false,
      ...?extra,
    };
    expect(RoomSummary.fromJson(json()).mode, isNull);
    expect(RoomSummary.fromJson(json(extra: {'mode': 'dice'})).mode, 'dice');
    expect(
      RoomSummary.fromJson(
        json(extra: {'options': {'mode': 'wheel'}}),
      ).mode,
      'wheel',
    );
  });

  group('the Iraj fal', () {
    test('GET fal/iraj reads the poem and its blocks', () async {
      final adapter = FakeAdapter(
        (r) => jsonBody(200, {
          'poem': {
            'id': 7,
            'title': 'عنوان آزمایشی',
            'form': 'masnavi',
            'source_url': '/iraj/test',
            'lines': ['الف', 'ب', 'ج', 'د', 'ه'],
            'positions': [0, 1, 2, 3, -1],
            'summary': ' خلاصه ',
          },
        }),
      );
      final api = GamesApi(fakeDio(adapter));
      final poem = await api.irajFal('g1');
      expect(adapter.requests.single.uri.path, '$_base/fal/iraj');
      expect(adapter.requests.single.method, 'GET');
      expect(poem.id, '7');
      expect(poem.summary, 'خلاصه');
      expect(poem.sourceUrl, '/iraj/test');
      expect(
        [for (final b in poem.blocks) (b.kind, b.first, b.second)],
        [
          (IrajBlockKind.couplet, 'الف', 'ب'),
          (IrajBlockKind.centred, 'ج', null),
          (IrajBlockKind.centred, 'د', null),
          (IrajBlockKind.paragraph, 'ه', null),
        ],
      );
    });

    test('missing positions read as paragraphs, an empty summary as null', () {
      final poem = IrajPoem.fromJson({
        'lines': ['الف', 'ب'],
        'summary': '  ',
      });
      expect(poem.positions, [-1, -1]);
      expect(poem.summary, isNull);
      expect(poem.blocks.map((b) => b.kind), [
        IrajBlockKind.paragraph,
        IrajBlockKind.paragraph,
      ]);
    });

    test('403 and 404 become their own codes', () async {
      for (final (status, code) in [
        (403, GamesErrors.levelNotAllowed),
        (404, GamesErrors.falUnavailable),
      ]) {
        final api = GamesApi(
          fakeDio(FakeAdapter((r) => errorBody(status, code))),
        );
        await expectLater(
          api.irajFal('g1'),
          throwsA(
            isA<GamesException>()
                .having((e) => e.code, 'code', code)
                .having((e) => e.statusCode, 'status', status),
          ),
        );
      }
    });

    test('an answer without a poem is an unknown error', () async {
      final api = GamesApi(fakeDio(FakeAdapter((r) => jsonBody(200, {}))));
      await expectLater(
        api.irajFal('g1'),
        throwsA(
          isA<GamesException>().having(
            (e) => e.code,
            'code',
            GamesErrors.unknown,
          ),
        ),
      );
    });
  });

  test('a poll sends the revision and the wait; 204 is null', () async {
    final adapter = FakeAdapter((r) => jsonBody(204, null));
    final api = GamesApi(fakeDio(adapter));
    expect(await api.room('g1', 'r1', afterRev: 4, wait: 20), isNull);
    final uri = adapter.requests.single.uri;
    expect(uri.path, '$_base/rooms/r1');
    expect(uri.queryParameters, {'after_rev': '4', 'wait': '20'});
  });

  test('the first read has no query', () async {
    final adapter = FakeAdapter((r) => jsonBody(200, roomJson(rev: 3)));
    final api = GamesApi(fakeDio(adapter));
    final room = await api.room('g1', 'r1');
    expect(room!.rev, 3);
    expect(adapter.requests.single.uri.queryParameters, isEmpty);
  });

  test('an action carries its id, the player and the data', () async {
    final adapter = FakeAdapter((r) => jsonBody(200, roomJson()));
    final api = GamesApi(fakeDio(adapter));
    await api.action(
      'g1',
      'r1',
      actionId: 'a-1',
      playerId: 'p1',
      type: 'vote',
      data: {'agree': true},
    );
    final request = adapter.requests.single;
    expect(request.method, 'POST');
    expect(request.path, '$_base/rooms/r1/actions');
    expect(request.body, {
      'action_id': 'a-1',
      'player_id': 'p1',
      'type': 'vote',
      'data': {'agree': true},
    });
  });

  test('open sends game, level and options', () async {
    final adapter = FakeAdapter((r) => jsonBody(201, roomJson()));
    final api = GamesApi(fakeDio(adapter));
    await api.open(
      'g1',
      game: 'pantomime',
      level: 'family',
      options: {'rounds': 2},
    );
    expect(adapter.requests.single.body, {
      'game': 'pantomime',
      'level': 'family',
      'options': {'rounds': 2},
    });
  });

  test('errors keep the code of the module', () async {
    final adapter = FakeAdapter((r) => errorBody(403, 'games_locked'));
    final api = GamesApi(fakeDio(adapter));
    await expectLater(
      api.open('g1', game: 'chance', level: 'family', options: {}),
      throwsA(
        isA<GamesException>()
            .having((e) => e.code, 'code', GamesErrors.gamesLocked)
            .having((e) => e.statusCode, 'status', 403)
            .having((e) => e.retryable, 'retryable', isFalse),
      ),
    );
  });

  test('a server error can be retried, a bad body is unknown', () async {
    final adapter = FakeAdapter((r) => jsonBody(500, {'detail': 'x'}));
    final api = GamesApi(fakeDio(adapter));
    await expectLater(
      api.home('g1'),
      throwsA(isA<GamesException>().having((e) => e.retryable, 'r', isTrue)),
    );
    final broken = GamesApi(
      fakeDio(FakeAdapter((r) => jsonBody(200, ['not', 'an', 'object']))),
    );
    await expectLater(
      broken.home('g1'),
      throwsA(
        isA<GamesException>().having((e) => e.code, 'code', 'unknown'),
      ),
    );
  });
}
