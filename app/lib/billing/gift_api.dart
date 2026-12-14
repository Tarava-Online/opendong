import 'package:dio/dio.dart';

import '../api/api_error.dart';

/// The gift of a group (`GroupGift`, ADR-0011 "Gift codes"): chat and a
/// limited number of photos for a limited time.
class GroupGift {
  const GroupGift({
    required this.active,
    required this.validUntil,
    required this.photosMax,
    required this.photosUsed,
    required this.bytesMax,
    required this.bytesUsed,
  });

  factory GroupGift.fromJson(Map<String, Object?> json) => GroupGift(
    active: json['active']! as bool,
    validUntil: DateTime.parse(json['valid_until']! as String).toUtc(),
    photosMax: json['photos_max']! as int,
    photosUsed: json['photos_used']! as int,
    bytesMax: json['bytes_max']! as int,
    bytesUsed: json['bytes_used']! as int,
  );

  final bool active;
  final DateTime validUntil;
  final int photosMax;
  final int photosUsed;
  final int bytesMax;
  final int bytesUsed;

  int get photosLeft => photosUsed >= photosMax ? 0 : photosMax - photosUsed;

  bool get full => photosLeft == 0 || bytesUsed >= bytesMax;
}

/// What a member may know about the gift. The default is also what a server
/// without gift codes means: no gift, and no code can be used.
class GroupGiftState {
  const GroupGiftState({this.canRedeem = false, this.gift});

  factory GroupGiftState.fromJson(Map<String, Object?> json) {
    final gift = json['gift'];
    return GroupGiftState(
      canRedeem: json['can_redeem']! as bool,
      gift: gift == null
          ? null
          : GroupGift.fromJson(Map<String, Object?>.from(gift as Map)),
    );
  }

  /// A hint for what to offer; the server decides.
  final bool canRedeem;

  /// The newest gift, also after its end.
  final GroupGift? gift;

  /// The gift while it runs.
  GroupGift? get running => (gift?.active ?? false) ? gift : null;
}

/// Typed client for `/v1/groups/{id}/gift`. Every failure is an
/// [ApiException].
class GiftApi {
  GiftApi(this._dio);

  final Dio _dio;

  Future<GroupGiftState> state(String groupId) =>
      _guard(() => _dio.get<Object?>(_path(groupId)));

  /// Sending the same code again for the same group changes nothing, so a
  /// retry after a lost answer is safe.
  Future<GroupGiftState> redeem(String groupId, String code) => _guard(
    () => _dio.post<Object?>(_path(groupId), data: {'code': code}),
  );

  String _path(String groupId) =>
      '/v1/groups/${Uri.encodeComponent(groupId)}/gift';

  Future<GroupGiftState> _guard(
    Future<Response<Object?>> Function() call,
  ) async {
    try {
      final response = await call();
      return GroupGiftState.fromJson(
        Map<String, Object?>.from(response.data! as Map),
      );
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    } on FormatException {
      throw const ApiException(ApiErrorCode.unknown);
    } on TypeError {
      throw const ApiException(ApiErrorCode.unknown);
    }
  }
}
