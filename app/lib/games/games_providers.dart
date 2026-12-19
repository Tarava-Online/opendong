import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/group_models.dart';
import '../auth/auth_providers.dart';
import '../groups/group_providers.dart';
import 'game_models.dart';
import 'games_api.dart';

final gamesRepositoryProvider = Provider<GamesRepository>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return GamesApi(ref.watch(dioProvider));
});

/// A failed load shows its error and a retry button; no silent retries.
Duration? _noRetry(int retryCount, Object error) => null;

/// `GET /games`: whether this account may open a room, and the games.
final gamesHomeProvider = FutureProvider.autoDispose
    .family<GamesHome, String>((ref, groupId) {
      ref.watch(authControllerProvider.select((auth) => auth.user?.id));
      return ref.read(gamesRepositoryProvider).home(groupId);
    }, retry: _noRetry);

/// The open rooms of a group, newest first. The games home keeps it fresh
/// with a [RoomsListController] that hands its answers to [apply].
class OpenRoomsNotifier extends AsyncNotifier<List<RoomSummary>> {
  OpenRoomsNotifier(this.groupId);

  final String groupId;

  /// The token of the list now shown; null from an older server.
  String? token;

  @override
  Future<List<RoomSummary>> build() async {
    ref.watch(authControllerProvider.select((auth) => auth.user?.id));
    final answer = await ref
        .read(gamesRepositoryProvider)
        .roomsPoll(groupId);
    token = answer?.token;
    return answer?.rooms ?? const [];
  }

  /// Takes an answer of the live poll.
  void apply(RoomsAnswer answer) {
    token = answer.token;
    state = AsyncData(answer.rooms);
  }
}

final openRoomsProvider = AsyncNotifierProvider.autoDispose
    .family<OpenRoomsNotifier, List<RoomSummary>, String>(
      OpenRoomsNotifier.new,
      retry: _noRetry,
    );

/// The people this phone may play for: the signed-in member and the
/// dependents they are the guardian of.
final myGamePeopleProvider = FutureProvider.autoDispose
    .family<List<Person>, String>((ref, groupId) async {
      final me = ref.watch(currentGroupProvider.select((g) => g?.myPersonId));
      final people = await ref.read(groupsApiProvider).people(groupId);
      return [
        for (final p in people)
          if (!p.isDeleted &&
              (p.isMe || (me != null && p.guardianPersonId == me)))
            p,
      ];
    }, retry: _noRetry);
