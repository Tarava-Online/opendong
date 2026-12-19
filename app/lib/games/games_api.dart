import 'package:dio/dio.dart';

import '../api/api_error.dart';
import 'game_models.dart';
import 'iraj_models.dart';

/// Error codes of the games module (`contract/games.md`, "Errors").
abstract final class GamesErrors {
  static const gamesLocked = 'games_locked';
  static const levelNotAllowed = 'level_not_allowed';
  static const notAllowed = 'not_allowed';

  /// The account has not confirmed its age (403).
  static const adultConfirmationRequired = 'adult_confirmation_required';
  static const notFound = 'not_found';
  static const wrongPhase = 'wrong_phase';
  static const notEnoughPlayers = 'not_enough_players';
  static const roomFull = 'room_full';
  static const tooManyRooms = 'too_many_rooms';
  static const invalidAction = 'invalid_action';

  /// A second `hold` in one turn of truth or dare (409).
  static const holdUsed = 'hold_used';
  static const rateLimited = 'rate_limited';

  /// The adult fal is not served (404 on `fal/iraj`).
  static const falUnavailable = 'fal_unavailable';

  /// No answer from the server.
  static const network = 'network';
  static const unknown = 'unknown';
}

/// A failed call of the games API: the server's own `error` code as text, so
/// that codes of this module need no entry in [ApiErrorCode].
class GamesException implements Exception {
  const GamesException(this.code, {this.statusCode, this.api});

  final String code;
  final int? statusCode;

  /// The generic classification, for messages the app already words.
  final ApiException? api;

  bool get isNetwork => code == GamesErrors.network;

  /// A failure that a retry of the same request may fix.
  bool get retryable =>
      isNetwork ||
      (statusCode != null && statusCode! >= 500) ||
      code == GamesErrors.rateLimited;

  factory GamesException.fromDio(DioException e) {
    final api = ApiException.fromDio(e);
    final data = e.response?.data;
    final wire = data is Map && data['error'] is String
        ? data['error']! as String
        : null;
    final code = api.code == ApiErrorCode.network
        ? GamesErrors.network
        : wire ?? api.code.wire;
    return GamesException(code, statusCode: api.statusCode, api: api);
  }

  @override
  String toString() => 'GamesException($code, status: $statusCode)';
}

/// The answer of `GET /rooms`: the rooms and, from a server that holds the
/// request, the token of this state of the list.
class RoomsAnswer {
  const RoomsAnswer(this.rooms, this.token);

  final List<RoomSummary> rooms;

  /// Null from an older server: the app then refreshes by a timer.
  final String? token;
}

/// What the games screens need from the server. The tests use a fake one.
abstract class GamesRepository {
  Future<GamesHome> home(String groupId);

  Future<List<RoomSummary>> rooms(String groupId);

  /// The list of open rooms as a long poll: with [afterToken] the server holds
  /// the request for up to [wait] seconds (0 to 20) and answers null (204)
  /// when the list is unchanged. Without it, it answers at once.
  Future<RoomsAnswer?> roomsPoll(
    String groupId, {
    String? afterToken,
    int wait = 0,
    CancelToken? cancel,
  });

  /// A poem of the adult fal. Throws [GamesException] `level_not_allowed`
  /// (403) or `fal_unavailable` (404). Never cached.
  Future<IrajPoem> irajFal(String groupId);

  Future<Room> open(
    String groupId, {
    required String game,
    required String level,
    required Map<String, Object?> options,
    String? name,
    List<String>? invitePersonIds,
  });

  /// The room, or null when [afterRev] is still the revision after the wait.
  Future<Room?> room(
    String groupId,
    String roomId, {
    int? afterRev,
    int wait = 0,
    CancelToken? cancel,
  });

  Future<Room> join(String groupId, String roomId, {List<String>? playerIds});

  /// Adds a guest without an account; this phone plays for them.
  Future<Room> addGuest(
    String groupId,
    String roomId, {
    required String name,
    required String band,
  });

  Future<void> leave(String groupId, String roomId, {List<String>? playerIds});

  Future<Room> patchPlayer(
    String groupId,
    String roomId,
    String playerId,
    Map<String, Object?> changes,
  );

  Future<Room> start(String groupId, String roomId);

  Future<Room> again(String groupId, String roomId);

  Future<void> close(String groupId, String roomId);

  /// [actionId] makes a repeat harmless: the server answers the current room.
  Future<Room> action(
    String groupId,
    String roomId, {
    required String actionId,
    required String playerId,
    required String type,
    Map<String, Object?> data = const {},
  });
}

/// Typed client for `/v1/groups/{id}/games`. Every failure is a
/// [GamesException].
class GamesApi implements GamesRepository {
  GamesApi(this._dio);

  final Dio _dio;

  String _base(String groupId) =>
      '/v1/groups/${Uri.encodeComponent(groupId)}/games';

  String _room(String groupId, String roomId) =>
      '${_base(groupId)}/rooms/${Uri.encodeComponent(roomId)}';

  @override
  Future<GamesHome> home(String groupId) => _guard(() async {
    final response = await _dio.get<Object?>(_base(groupId));
    return GamesHome.fromJson(_object(response.data));
  });

  @override
  Future<List<RoomSummary>> rooms(String groupId) => _guard(() async {
    final response = await _dio.get<Object?>('${_base(groupId)}/rooms');
    return _summaries(_object(response.data));
  });

  @override
  Future<RoomsAnswer?> roomsPoll(
    String groupId, {
    String? afterToken,
    int wait = 0,
    CancelToken? cancel,
  }) => _guard(() async {
    final response = await _dio.get<Object?>(
      '${_base(groupId)}/rooms',
      queryParameters: {
        'after_token': ?afterToken,
        if (afterToken != null) 'wait': wait,
      },
      cancelToken: cancel,
      // The server holds the request for up to `wait` seconds.
      options: Options(receiveTimeout: Duration(seconds: wait + 15)),
    );
    if (response.statusCode == 204 || response.data == null) return null;
    final data = response.data;
    if (data is String && data.isEmpty) return null;
    final body = _object(data);
    final token = body['token'];
    return RoomsAnswer(_summaries(body), token is String ? token : null);
  });

  List<RoomSummary> _summaries(Map<String, Object?> body) {
    final list = body['rooms'];
    return [
      if (list is List)
        for (final item in list)
          if (item is Map) RoomSummary.fromJson(Map<String, Object?>.from(item)),
    ];
  }

  @override
  Future<IrajPoem> irajFal(String groupId) => _guard(() async {
    final response = await _dio.get<Object?>('${_base(groupId)}/fal/iraj');
    final poem = _object(response.data)['poem'];
    if (poem is! Map) throw const FormatException('no poem');
    return IrajPoem.fromJson(Map<String, Object?>.from(poem));
  });

  @override
  Future<Room> open(
    String groupId, {
    required String game,
    required String level,
    required Map<String, Object?> options,
    String? name,
    List<String>? invitePersonIds,
  }) => _room$(
    () => _dio.post<Object?>(
      '${_base(groupId)}/rooms',
      data: {
        'game': game,
        'level': level,
        'options': options,
        if (name != null && name.trim().isNotEmpty) 'name': name.trim(),
        if (invitePersonIds != null && invitePersonIds.isNotEmpty)
          'invite_person_ids': invitePersonIds,
      },
    ),
  );

  @override
  Future<Room?> room(
    String groupId,
    String roomId, {
    int? afterRev,
    int wait = 0,
    CancelToken? cancel,
  }) => _guard(() async {
    final response = await _dio.get<Object?>(
      _room(groupId, roomId),
      queryParameters: {
        'after_rev': ?afterRev,
        if (afterRev != null) 'wait': wait,
      },
      cancelToken: cancel,
      // The server holds the request for up to `wait` seconds.
      options: Options(receiveTimeout: Duration(seconds: wait + 15)),
    );
    if (response.statusCode == 204 || response.data == null) return null;
    final data = response.data;
    if (data is String && data.isEmpty) return null;
    return Room.fromJson(_object(data));
  });

  @override
  Future<Room> join(String groupId, String roomId, {List<String>? playerIds}) =>
      _room$(
        () => _dio.post<Object?>(
          '${_room(groupId, roomId)}/join',
          data: {'player_ids': ?playerIds},
        ),
      );

  @override
  Future<Room> addGuest(
    String groupId,
    String roomId, {
    required String name,
    required String band,
  }) => _room$(
    () => _dio.post<Object?>(
      '${_room(groupId, roomId)}/guests',
      data: {'name': name, 'band': band},
    ),
  );

  @override
  Future<void> leave(
    String groupId,
    String roomId, {
    List<String>? playerIds,
  }) => _guard(() async {
    await _dio.post<Object?>(
      '${_room(groupId, roomId)}/leave',
      data: {'player_ids': ?playerIds},
    );
  });

  @override
  Future<Room> patchPlayer(
    String groupId,
    String roomId,
    String playerId,
    Map<String, Object?> changes,
  ) => _room$(
    () => _dio.patch<Object?>(
      '${_room(groupId, roomId)}/players/${Uri.encodeComponent(playerId)}',
      data: changes,
    ),
  );

  @override
  Future<Room> start(String groupId, String roomId) => _room$(
    () => _dio.post<Object?>(
      '${_room(groupId, roomId)}/start',
      data: const <String, Object?>{},
    ),
  );

  @override
  Future<Room> again(String groupId, String roomId) => _room$(
    () => _dio.post<Object?>(
      '${_room(groupId, roomId)}/again',
      data: const <String, Object?>{},
    ),
  );

  @override
  Future<void> close(String groupId, String roomId) => _guard(() async {
    await _dio.delete<Object?>(_room(groupId, roomId));
  });

  @override
  Future<Room> action(
    String groupId,
    String roomId, {
    required String actionId,
    required String playerId,
    required String type,
    Map<String, Object?> data = const {},
  }) => _room$(
    () => _dio.post<Object?>(
      '${_room(groupId, roomId)}/actions',
      data: {
        'action_id': actionId,
        'player_id': playerId,
        'type': type,
        'data': data,
      },
    ),
  );

  Map<String, Object?> _object(Object? data) {
    if (data is Map) return Map<String, Object?>.from(data);
    throw const FormatException('not an object');
  }

  Future<Room> _room$(Future<Response<Object?>> Function() call) =>
      _guard(() async => Room.fromJson(_object((await call()).data)));

  Future<T> _guard<T>(Future<T> Function() call) async {
    try {
      return await call();
    } on DioException catch (e) {
      throw GamesException.fromDio(e);
    } on FormatException {
      throw const GamesException(GamesErrors.unknown);
    } on TypeError {
      throw const GamesException(GamesErrors.unknown);
    }
  }
}
