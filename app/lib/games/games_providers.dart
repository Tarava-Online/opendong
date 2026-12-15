import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_providers.dart';
import 'game_models.dart';
import 'games_api.dart';
import 'room_controller.dart';

final gamesRepositoryProvider = Provider<GamesRepository>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return GamesApi(ref.watch(dioProvider));
});

/// `GET /games`: whether this account may open a room, and the games.
final gamesHomeProvider = FutureProvider.autoDispose.family<GamesHome, String>((
  ref,
  groupId,
) {
  ref.watch(authControllerProvider.select((auth) => auth.user?.id));
  return ref.read(gamesRepositoryProvider).home(groupId);
});

/// The open rooms of a group, newest first.
final openRoomsProvider = FutureProvider.autoDispose
    .family<List<RoomSummary>, String>((ref, groupId) {
      ref.watch(authControllerProvider.select((auth) => auth.user?.id));
      return ref.read(gamesRepositoryProvider).rooms(groupId);
    });

/// A room of a group; the key is (group id, room id).
typedef RoomKey = ({String groupId, String roomId});

/// The controller of one room. It does not poll until the screen calls
/// `start()`, and it stops when nothing watches it any more.
final roomControllerProvider = Provider.autoDispose
    .family<RoomController, RoomKey>((ref, key) {
      final controller = RoomController(
        repository: ref.read(gamesRepositoryProvider),
        groupId: key.groupId,
        roomId: key.roomId,
      );
      ref.onDispose(controller.dispose);
      return controller;
    });
