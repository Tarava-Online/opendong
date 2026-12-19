import 'package:dongino/games/game_models.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';

void main() {
  test('a room is parsed with its players and ignores unknown fields', () {
    final json = roomJson(
      game: 'chance',
      status: 'lobby',
      rev: 7,
      deadline: fixtureNow + 5000,
      players: [
        playerJson('p1', name: 'علی', team: 0),
        playerJson('p3', name: 'نیکا', dependent: true, band: 'child'),
      ],
      mine: ['p1', 'p3'],
      options: {'mode': 'dice'},
    )..['future_field'] = {'a': 1};
    final room = Room.fromJson(json);
    expect(room.id, 'r1');
    expect(room.rev, 7);
    expect(room.now, fixtureNow);
    expect(room.deadline, fixtureNow + 5000);
    expect(room.isHost, isTrue);
    expect(room.players.map((p) => p.id), ['p1', 'p3']);
    expect(room.players[1].dependent, isTrue);
    expect(room.players[1].band, Bands.child);
    expect(room.players[1].team, isNull);
    expect(room.controls('p3'), isTrue);
    expect(room.mine.length, 2);
    expect(room.options['mode'], 'dice');
    expect(room.view, isNull);
  });

  test('an unknown game gets the unknown view', () {
    final room = Room.fromJson(
      roomJson(game: 'quiz', view: {'phase': 'q1', 'x': 1}),
    );
    expect(room.knownGame, isFalse);
    expect(room.view, isA<UnknownGameView>());
    expect(room.view!.phase, 'q1');
  });

  test('an unknown phase and an unknown band do not crash', () {
    final room = Room.fromJson(
      roomJson(
        view: {'phase': 'dancing', 'team_scores': [1]},
        players: [playerJson('p1', band: 'giant')],
      ),
    );
    final view = room.view! as PantomimeView;
    expect(view.phase, 'dancing');
    expect(view.teamScores, [1, 0]);
    expect(room.players.single.band, 'giant');
  });

  test('a player that left is not one of mine', () {
    final room = Room.fromJson(
      roomJson(
        mine: ['p1', 'p2'],
        players: [playerJson('p1'), playerJson('p2', left: true)],
      ),
    );
    expect(room.mine.map((p) => p.id), ['p1']);
  });

  test('pantomime view', () {
    final room = Room.fromJson(
      roomJson(
        view: {
          'phase': 'acting',
          'round': 2,
          'rounds': 3,
          'team': 1,
          'actor_id': 'p1',
          'secret': {'player_id': 'p1', 'text': 'شتر', 'category': 'animal'},
          'team_scores': [3, 4],
          'words_done': 7,
          'word': null,
          'objection': null,
          'objections_left': [1, 0],
          'vote': {
            'yes': 1,
            'no': 2,
            'voters': 5,
            'mine': {'p2': true, 'p3': false},
          },
          'last': {
            'team': 0,
            'actor_id': 'p2',
            'word': 'میز',
            'outcome': 'foul',
          },
        },
      ),
    );
    final v = room.view! as PantomimeView;
    expect(v.phase, PantomimeView.acting);
    expect(v.round, 2);
    expect(v.team, 1);
    expect(v.secret!.text, 'شتر');
    expect(v.teamScores, [3, 4]);
    expect(v.objection, isFalse);
    expect(v.objectionsLeft, [1, 0]);
    expect(v.vote.voters, 5);
    expect(v.vote.mine, {'p2': true, 'p3': false});
    expect(v.last!.outcome, 'foul');
  });

  test('a secret without text is dropped', () {
    expect(Secret.fromJson({'player_id': 'p1'}), isNull);
    expect(Secret.fromJson(null), isNull);
  });

  test('truth_dare view', () {
    final room = Room.fromJson(
      roomJson(
        game: 'truth_dare',
        view: {
          'phase': 'card',
          'player_id': 'p2',
          'card': {'id': 'c1', 'kind': 'truth', 'text': 'یک راز'},
          'cards_left': 12,
          'passes_left': 1,
          'vote': {'yes': 0, 'no': 0, 'voters': 2, 'mine': null},
        },
      ),
    );
    final v = room.view! as TruthDareView;
    expect(v.playerId, 'p2');
    expect(v.card!.kind, 'truth');
    expect(v.cardsLeft, 12);
    expect(v.passesLeft, 1);
    expect(v.vote.mine, isEmpty);
  });

  test('esm_famil view with a sheet', () {
    final room = Room.fromJson(
      roomJson(
        game: 'esm_famil',
        view: {
          'phase': 'check',
          'round': 1,
          'rounds': 3,
          'letter': 'س',
          'columns': ['name', 'city'],
          'submitted': ['p1'],
          'my_answers': {
            'p1': {'name': 'سارا'},
          },
          'sheet': [
            {
              'player_id': 'p1',
              'answers': {
                'name': {
                  'text': 'سارا',
                  'points': 10,
                  'rejected': false,
                  'votes_against': 0,
                },
                'city': {
                  'text': 'سمنان',
                  'points': 0,
                  'rejected': true,
                  'votes_against': 2,
                },
              },
            },
          ],
        },
      ),
    );
    final v = room.view! as EsmFamilView;
    expect(v.letter, 'س');
    expect(v.columns, ['name', 'city']);
    expect(v.myAnswers['p1']!['name'], 'سارا');
    expect(v.sheet!.single.answers['city']!.rejected, isTrue);
    expect(v.sheet!.single.answers['name']!.points, 10);
  });

  test('esm_famil write phase has no sheet', () {
    final room = Room.fromJson(
      roomJson(game: 'esm_famil', view: {'phase': 'write', 'sheet': null}),
    );
    expect((room.view! as EsmFamilView).sheet, isNull);
  });

  test('chance view', () {
    final room = Room.fromJson(
      roomJson(
        game: 'chance',
        view: {
          'phase': 'shown',
          'mode': 'dice',
          'card': null,
          'weights': [
            {'player_id': 'p1', 'weight': 100},
            {'player_id': 'p2', 'weight': 140},
          ],
          'picked_id': 'p2',
          'face': 3,
          'face_weights': [34, 27, 19, 12, 5, 3],
          'sips': 3,
          'ratings': {
            'yes': 1,
            'no': 0,
            'mine': {'p1': false},
          },
          'history': [
            {'player_id': 'p1', 'text': null, 'face': 5},
          ],
        },
      ),
    );
    final v = room.view! as ChanceView;
    expect(v.mode, ChanceView.dice);
    expect(v.weights.map((w) => w.weight), [100, 140]);
    expect(v.pickedId, 'p2');
    expect(v.face, 3);
    expect(v.sips, 3);
    expect(v.ratings.yes, 1);
    expect(v.ratings.mine, {'p1': false});
    expect(v.faceWeights, [34, 27, 19, 12, 5, 3]);
    expect(v.history.single.face, 5);
  });

  test('the home answer marks unknown games', () {
    final home = GamesHome.fromJson({
      'can_open': false,
      'games': [
        {
          'game': 'pantomime',
          'levels': ['family', 'friends'],
          'min_players': 4,
          'max_players': 20,
        },
        {'game': 'quiz', 'levels': ['family'], 'min_players': 2},
      ],
    });
    expect(home.canOpen, isFalse);
    expect(home.games.first.known, isTrue);
    expect(home.games.first.levels, ['family', 'friends']);
    expect(home.games.last.known, isFalse);
  });

  test('a room summary is parsed', () {
    final s = RoomSummary.fromJson({
      'id': 'r9',
      'game': 'quiz',
      'level': 'family',
      'status': 'lobby',
      'host_id': 'p1',
      'player_count': 3,
      'joined': true,
      'extra': 1,
    });
    expect(s.known, isFalse);
    expect(s.playerCount, 3);
    expect(s.joined, isTrue);
  });
}
