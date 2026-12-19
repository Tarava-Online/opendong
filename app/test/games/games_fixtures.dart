import 'dart:async';

import 'package:dio/dio.dart';
import 'package:dongino/games/game_models.dart';
import 'package:dongino/games/games_api.dart';
import 'package:dongino/games/iraj_models.dart';

/// Server time of the fixtures, in milliseconds.
const fixtureNow = 1765800000000;

Map<String, Object?> playerJson(
  String id, {
  String? name,
  bool dependent = false,
  String band = 'adult',
  bool nokhodi = false,
  bool guest = false,
  bool driver = false,
  int? team,
  int score = 0,
  bool left = false,
}) => {
  'id': id,
  'name': name ?? 'نام $id',
  'dependent': dependent,
  'band': band,
  'nokhodi': nokhodi,
  'guest': guest,
  'driver': driver,
  'team': team,
  'score': score,
  'left': left,
};

/// A room as the server answers it. [players] default to two adults (`p1`,
/// `p2`) of which this phone controls `p1`.
Map<String, Object?> roomJson({
  String id = 'r1',
  String game = 'pantomime',
  String level = 'family',
  String status = 'playing',
  int rev = 1,
  int now = fixtureNow,
  int? deadline,
  String hostId = 'p1',
  bool isHost = true,
  List<String> mine = const ['p1'],
  List<Map<String, Object?>>? players,
  Map<String, Object?> options = const {},
  Map<String, Object?>? view,
}) => {
  'id': id,
  'group_id': 'g1',
  'game': game,
  'level': level,
  'status': status,
  'rev': rev,
  'now': now,
  'deadline': deadline,
  'host_id': hostId,
  'is_host': isHost,
  'my_player_ids': mine,
  'players':
      players ??
      [
        playerJson('p1', name: 'علی', team: 0),
        playerJson('p2', name: 'رضا', team: 1),
      ],
  'options': options,
  'view': view,
};

Room parseRoom(Map<String, Object?> json) => Room.fromJson(json);

/// One call of the long poll, held until the test answers it.
class PendingPoll {
  PendingPoll(this.afterRev, this.wait);

  final int? afterRev;
  final int wait;
  final Completer<Room?> completer = Completer<Room?>();

  void answer(Room? room) => completer.complete(room);

  void fail(GamesException e) => completer.completeError(e);
}

/// One call of the rooms long poll.
class PendingRoomsPoll {
  PendingRoomsPoll(this.afterToken, this.wait, this.cancel);

  final String? afterToken;
  final int wait;
  final CancelToken? cancel;
  final Completer<RoomsAnswer?> completer = Completer<RoomsAnswer?>();

  bool get cancelled => cancel?.isCancelled ?? false;
  bool get answered => completer.isCompleted;

  void answer(List<RoomSummary> rooms, String? token) =>
      completer.complete(RoomsAnswer(rooms, token));

  /// 204: nothing changed.
  void unchanged() => completer.complete(null);
}

class RecordedAction {
  RecordedAction(this.actionId, this.playerId, this.type, this.data);

  final String actionId;
  final String playerId;
  final String type;
  final Map<String, Object?> data;
}

/// A repository that records its calls. Polls wait for the test; everything
/// else answers [answer] (or fails with the next entry of [failures]).
class FakeGamesRepository implements GamesRepository {
  FakeGamesRepository({Room? answer}) : answer = answer ?? parseRoom(roomJson());

  Room answer;
  final List<PendingPoll> polls = [];
  final List<RecordedAction> actions = [];
  final List<String> calls = [];

  /// Consumed one per call of `action`; null lets the call succeed.
  final List<GamesException?> failures = [];

  GamesHome homeAnswer = const GamesHome(canOpen: true, games: []);
  List<RoomSummary> roomList = const [];
  Map<String, Object?>? lastOpen;

  /// The `name` and `invite_person_ids` of the last `open`.
  String? lastOpenName;
  List<String>? lastOpenInvites;

  /// What `open` throws; null lets it succeed.
  GamesException? openFailure;

  /// What `patchPlayer` throws; null lets it succeed.
  GamesException? patchFailure;

  @override
  Future<Room?> room(
    String groupId,
    String roomId, {
    int? afterRev,
    int wait = 0,
    CancelToken? cancel,
  }) {
    final poll = PendingPoll(afterRev, wait);
    polls.add(poll);
    return poll.completer.future;
  }

  @override
  Future<Room> action(
    String groupId,
    String roomId, {
    required String actionId,
    required String playerId,
    required String type,
    Map<String, Object?> data = const {},
  }) async {
    actions.add(RecordedAction(actionId, playerId, type, data));
    if (failures.isNotEmpty) {
      final failure = failures.removeAt(0);
      if (failure != null) throw failure;
    }
    return answer;
  }

  /// How often the catalog was asked for.
  int homeCalls = 0;

  /// Consumed one per call of `join`; null lets the call succeed.
  final List<GamesException?> joinFailures = [];

  /// Consumed one per call of `start`; null lets the call succeed.
  final List<GamesException?> startFailures = [];

  @override
  Future<GamesHome> home(String groupId) async {
    homeCalls++;
    return homeAnswer;
  }

  @override
  Future<List<RoomSummary>> rooms(String groupId) async => roomList;

  /// Every call of the rooms long poll, in order.
  final List<PendingRoomsPoll> roomPolls = [];

  /// The token of [roomList]; null plays an older server (no `token`).
  String? roomsToken = 't0';

  /// A plain read (no `afterToken`) answers [roomList] at once. A read with a
  /// token waits until the test answers it, or is cancelled.
  @override
  Future<RoomsAnswer?> roomsPoll(
    String groupId, {
    String? afterToken,
    int wait = 0,
    CancelToken? cancel,
  }) {
    final poll = PendingRoomsPoll(afterToken, wait, cancel);
    roomPolls.add(poll);
    if (afterToken == null) {
      poll.completer.complete(RoomsAnswer(roomList, roomsToken));
    }
    return poll.completer.future;
  }

  /// What `irajFal` answers (the next entry is used first, then the last
  /// one again); a [GamesException] entry is thrown.
  final List<Object> irajAnswers = [];

  /// When set and true, `irajFal` fails with `adult_confirmation_required`
  /// before it looks at [irajAnswers].
  bool Function()? irajGate;
  int irajCalls = 0;

  @override
  Future<IrajPoem> irajFal(String groupId) async {
    irajCalls++;
    final gate = irajGate;
    if (gate != null && gate()) {
      throw const GamesException(
        GamesErrors.adultConfirmationRequired,
        statusCode: 403,
      );
    }
    if (irajAnswers.isEmpty) {
      throw const GamesException(GamesErrors.falUnavailable);
    }
    final next = irajAnswers.length > 1
        ? irajAnswers.removeAt(0)
        : irajAnswers.first;
    if (next is GamesException) throw next;
    return next as IrajPoem;
  }

  @override
  Future<Room> open(
    String groupId, {
    required String game,
    required String level,
    required Map<String, Object?> options,
    String? name,
    List<String>? invitePersonIds,
  }) async {
    calls.add('open');
    lastOpen = {'game': game, 'level': level, 'options': options};
    lastOpenName = name;
    lastOpenInvites = invitePersonIds;
    final failure = openFailure;
    if (failure != null) throw failure;
    return answer;
  }

  @override
  Future<Room> join(
    String groupId,
    String roomId, {
    List<String>? playerIds,
  }) async {
    calls.add('join ${playerIds?.join(',')}');
    if (joinFailures.isNotEmpty) {
      final failure = joinFailures.removeAt(0);
      if (failure != null) throw failure;
    }
    return answer;
  }

  @override
  Future<Room> addGuest(
    String groupId,
    String roomId, {
    required String name,
    required String band,
  }) async {
    calls.add('guest $name $band');
    return answer;
  }

  @override
  Future<void> leave(
    String groupId,
    String roomId, {
    List<String>? playerIds,
  }) async {
    calls.add(playerIds == null ? 'leave' : 'leave ${playerIds.join(',')}');
  }

  @override
  Future<Room> patchPlayer(
    String groupId,
    String roomId,
    String playerId,
    Map<String, Object?> changes,
  ) async {
    calls.add('patch $playerId $changes');
    final failure = patchFailure;
    if (failure != null) throw failure;
    return answer;
  }

  @override
  Future<Room> start(String groupId, String roomId) async {
    calls.add('start');
    if (startFailures.isNotEmpty) {
      final failure = startFailures.removeAt(0);
      if (failure != null) throw failure;
    }
    return answer;
  }

  @override
  Future<Room> again(String groupId, String roomId) async {
    calls.add('again');
    return answer;
  }

  @override
  Future<void> close(String groupId, String roomId) async {
    calls.add('close');
  }
}
