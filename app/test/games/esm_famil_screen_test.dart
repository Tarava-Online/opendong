import 'package:dongino/features/games/esm_famil_screen.dart';
import 'package:dongino/games/game_models.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'games_fixtures.dart';
import 'games_pump.dart';

const _columns = ['name', 'family', 'city', 'food', 'animal', 'fruit'];

Map<String, Object?> _write({
  int round = 1,
  List<String> submitted = const [],
  Map<String, Object?> mine = const {},
}) => {
  'phase': 'write',
  'round': round,
  'rounds': 3,
  'letter': 'س',
  'columns': _columns,
  'submitted': submitted,
  'my_answers': mine,
  'sheet': null,
};

Map<String, Object?> _cell(String text, {int points = 10, bool rejected = false}) => {
  'text': text,
  'points': points,
  'rejected': rejected,
  'votes_against': 0,
};

Map<String, Object?> _check({int round = 1}) => {
  'phase': 'check',
  'round': round,
  'rounds': 3,
  'letter': 'س',
  'columns': _columns,
  'submitted': ['p1', 'p2'],
  'my_answers': {},
  'sheet': [
    {
      'player_id': 'p1',
      'answers': {
        for (final c in _columns) c: _cell('سس-$c'),
      },
    },
    {
      'player_id': 'p2',
      'answers': {
        for (final c in _columns) c: _cell('سر-$c', points: 5),
        'city': _cell('', points: 0),
      },
    },
  ],
};

Room _room(
  Map<String, Object?> view, {
  List<String> mine = const ['p1'],
  bool host = true,
  int? deadline,
}) => parseRoom(
  roomJson(
    game: 'esm_famil',
    mine: mine,
    isHost: host,
    hostId: 'p1',
    deadline: deadline,
    view: view,
    players: [
      playerJson('p1', name: 'علی'),
      playerJson('p2', name: 'رضا'),
      playerJson('p3', name: 'نیکا', dependent: true, band: 'child'),
    ],
  ),
);

Future<GameRig> _pump(
  WidgetTester tester,
  Room room, {
  Brightness brightness = Brightness.light,
}) async {
  final rig = GameRig();
  await pumpGame(
    tester,
    EsmFamilScreen(room: room, controller: rig.controller),
    brightness: brightness,
  );
  return rig;
}

void main() {
  testWidgets('write: a field for every column, with the letter and time', (
    tester,
  ) async {
    await _pump(
      tester,
      _room(_write(), deadline: fixtureNow + 120000),
    );
    expect(textOf(tester, const Key('ef-letter')), 'س');
    expect(find.text('۲:۰۰'), findsOneWidget);
    for (final c in _columns) {
      expect(find.byKey(Key('ef-field-p1-$c')), findsOneWidget);
    }
    // Names of the columns are the labels.
    expect(find.text('اسم'), findsOneWidget);
    expect(find.text('فامیل'), findsOneWidget);
  });

  testWidgets('write: saved answers fill the fields', (tester) async {
    await _pump(
      tester,
      _room(
        _write(
          mine: {
            'p1': {'name': 'سارا'},
          },
        ),
      ),
    );
    final field = tester.widget<TextField>(
      find.byKey(const Key('ef-field-p1-name')),
    );
    expect(field.controller!.text, 'سارا');
  });

  testWidgets('write: typing saves a draft after a pause, once', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_write()));
    await tester.enterText(find.byKey(const Key('ef-field-p1-name')), 'سارا');
    await tester.pump(const Duration(milliseconds: 300));
    expect(rig.repo.actions, isEmpty);
    await tester.enterText(
      find.byKey(const Key('ef-field-p1-city')),
      'سمنان',
    );
    await tester.pump(const Duration(milliseconds: 900));
    expect(rig.repo.actions, hasLength(1));
    final save = rig.lastAction;
    expect(save.type, 'save');
    expect(save.playerId, 'p1');
    final answers = save.data['answers']! as Map<String, Object?>;
    expect(answers['name'], 'سارا');
    expect(answers['city'], 'سمنان');
    expect(answers['food'], '');
  });

  testWidgets('write: submit sends the answers and cancels the draft', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_write()));
    await tester.enterText(find.byKey(const Key('ef-field-p1-name')), ' سارا ');
    // The focused field scrolls into view first.
    await tester.pump(const Duration(milliseconds: 400));
    await tapKey(tester, const Key('ef-submit-p1'));
    expect(rig.repo.actions, hasLength(1));
    expect(rig.lastAction.type, 'submit');
    expect((rig.lastAction.data['answers']! as Map)['name'], 'سارا');
    await tester.pump(const Duration(seconds: 2));
    // No draft after the submit.
    expect(rig.repo.actions, hasLength(1));
  });

  testWidgets('write: a submitted player sees the sent note, no fields', (
    tester,
  ) async {
    await _pump(tester, _room(_write(submitted: ['p1'])));
    expect(find.byKey(const Key('ef-sent-p1')), findsOneWidget);
    expect(find.byKey(const Key('ef-field-p1-name')), findsNothing);
  });

  testWidgets('write: a guardian fills in for the child too', (tester) async {
    final rig = await _pump(
      tester,
      _room(_write(submitted: ['p1']), mine: ['p1', 'p3']),
    );
    expect(find.byKey(const Key('ef-field-p3-name')), findsOneWidget);
    await tapKey(tester, const Key('ef-submit-p3'));
    expect(rig.lastAction.playerId, 'p3');
  });

  testWidgets('write: a new round starts with empty fields', (tester) async {
    final rig = GameRig();
    Future<void> show(Room room) => pumpGame(
      tester,
      EsmFamilScreen(room: room, controller: rig.controller),
    );
    await show(_room(_write()));
    await tester.enterText(find.byKey(const Key('ef-field-p1-name')), 'سارا');
    await tester.pump(const Duration(seconds: 2));
    await show(_room(_write(round: 2)));
    await tester.pump();
    final field = tester.widget<TextField>(
      find.byKey(const Key('ef-field-p1-name')),
    );
    expect(field.controller!.text, '');
  });

  testWidgets('check: the sheet shows every answer and scrolls sideways', (
    tester,
  ) async {
    await _pump(tester, _room(_check()));
    expect(find.byKey(const Key('ef-sheet')), findsOneWidget);
    expect(find.text('سس-name'), findsOneWidget);
    // The last column is outside the 360 px screen until the sheet scrolls.
    final scroll = find.byKey(const Key('ef-sheet-scroll'));
    expect(tester.getSize(find.byKey(const Key('ef-sheet'))).width, greaterThan(360));
    double x() => tester.getTopLeft(find.byKey(const Key('ef-row-p1'))).dx;
    // Right to left: the sheet starts at the right edge, so one of the two
    // drags moves it, whichever way the text runs.
    await tester.drag(scroll, const Offset(-200, 0));
    await tester.pump();
    final middle = x();
    await tester.drag(scroll, const Offset(400, 0));
    await tester.pump();
    expect(x(), isNot(middle));
    expect(tester.takeException(), isNull);
  });

  testWidgets('check: the page also scrolls down on a small phone', (
    tester,
  ) async {
    await _pump(tester, _room(_check()));
    final page = find.byType(SingleChildScrollView).first;
    await tester.drag(page, const Offset(0, -300));
    await tester.pump();
    // After the scroll the button is inside the 640 px high screen.
    final rect = tester.getRect(find.byKey(const Key('ef-confirm')));
    expect(rect.bottom, lessThanOrEqualTo(640));
    expect(rect.top, greaterThanOrEqualTo(0));
  });

  testWidgets('check: tapping an answer rejects it, tapping again takes it back', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_check(), mine: ['p2'], host: false));
    await tapKey(tester, const Key('ef-cell-p1-name'));
    expect(rig.lastAction.type, 'reject');
    expect(rig.lastAction.playerId, 'p2');
    expect(rig.lastAction.data, {'player_id': 'p1', 'column': 'name', 'on': true});
    await tester.pump();
    expect(find.text('رد شد'), findsOneWidget);
    await tapKey(tester, const Key('ef-cell-p1-name'));
    expect(rig.lastAction.data['on'], false);
    await tester.pump();
    expect(find.text('رد شد'), findsNothing);
  });

  testWidgets('check: an empty answer cannot be rejected', (tester) async {
    final rig = await _pump(tester, _room(_check()));
    await tester.ensureVisible(find.byKey(const Key('ef-cell-p2-city')));
    await tester.tap(find.byKey(const Key('ef-cell-p2-city')));
    await tester.pump();
    expect(rig.repo.actions, isEmpty);
  });

  testWidgets('check: the host confirms, others wait for the host', (
    tester,
  ) async {
    final rig = await _pump(tester, _room(_check()));
    await tapKey(tester, const Key('ef-confirm'));
    expect(rig.lastAction.type, 'confirm');
    await _pump(tester, _room(_check(), mine: ['p2'], host: false));
    expect(find.byKey(const Key('ef-confirm')), findsNothing);
    expect(find.byKey(const Key('ef-wait-confirm')), findsOneWidget);
  });

  testWidgets('an unknown phase is a plain waiting state', (tester) async {
    await _pump(tester, _room({'phase': 'bonus', 'columns': _columns}));
    expect(find.byKey(const Key('games-waiting')), findsOneWidget);
  });

  testWidgets('dark theme at scale 1.3 does not overflow', (tester) async {
    await _pump(tester, _room(_write()), brightness: Brightness.dark);
    await _pump(tester, _room(_check()), brightness: Brightness.dark);
    expect(tester.takeException(), isNull);
  });
}
