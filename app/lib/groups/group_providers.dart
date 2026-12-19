import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/api_error.dart';
import '../api/group_models.dart';
import '../api/groups_api.dart';
import '../auth/auth_providers.dart';
import '../auth/session_store.dart';

final groupsApiProvider = Provider<GroupsApi>((ref) {
  // Creating the auth client is what installs the token interceptor.
  ref.watch(authApiProvider);
  return GroupsApi(ref.watch(dioProvider));
});

/// The user's groups and pending invites. Held in memory only.
class GroupsState {
  const GroupsState({
    this.groups,
    this.selectedId,
    this.invites = const [],
    this.error,
  });

  /// Null until the list has been fetched.
  final List<Group>? groups;
  final String? selectedId;

  /// Pending phone invites to the user's own number.
  final List<PhoneInviteForMe> invites;

  /// Why the last fetch of [groups] failed.
  final ApiException? error;

  /// The selected group, else the first one.
  Group? get current {
    final list = groups;
    if (list == null || list.isEmpty) return null;
    return list.firstWhere((g) => g.id == selectedId, orElse: () => list.first);
  }

  /// Known to belong to no group (not merely "not loaded yet").
  bool get hasNoGroup => groups?.isEmpty ?? false;
}

final groupsControllerProvider =
    NotifierProvider<GroupsController, GroupsState>(GroupsController.new);

/// The group the app is showing.
final currentGroupProvider = Provider<Group?>(
  (ref) => ref.watch(groupsControllerProvider.select((s) => s.current)),
);

class GroupsController extends Notifier<GroupsState> {
  GroupsApi get _api => ref.read(groupsApiProvider);
  SessionStore get _session => ref.read(sessionStoreProvider);

  /// Changes with the signed-in account: answers for an earlier one are
  /// dropped.
  int _epoch = 0;

  /// Counts local changes, so that a slow fetch cannot undo a newer one.
  int _revision = 0;
  int _inviteRevision = 0;
  Future<void>? _loading;
  bool _ready = false;
  String? _userId;
  String? _invitesReadFor;

  /// The account whose invite list [state] holds, or null while it has not been
  /// read (or the last read failed) for the signed-in one.
  String? get invitesReadFor => _invitesReadFor;

  @override
  GroupsState build() {
    // Null until the profile has been loaded.
    final userId = ref.watch(
      authControllerProvider.select(
        (auth) => auth.status == AuthStatus.signedIn ? auth.user?.id : null,
      ),
    );
    _epoch++;
    _loading = null;
    _userId = userId;
    _invitesReadFor = null;
    _ready = userId != null;
    if (_ready) Future.microtask(refresh);
    return const GroupsState();
  }

  bool _isCurrent(int epoch) => ref.mounted && epoch == _epoch;

  /// Fetches groups and invites; calls made while one is running share it.
  Future<void> refresh() {
    final running = _loading;
    if (running != null) return running;
    if (!ref.mounted || !_ready) return Future<void>.value();
    late final Future<void> started;
    started = Future.wait([_refreshGroups(), refreshInvites()])
        .then<void>((_) {})
        .whenComplete(() {
          if (identical(_loading, started)) _loading = null;
        });
    return _loading = started;
  }

  Future<void> _refreshGroups() async {
    final epoch = _epoch;
    if (state.error != null) _emit(error: null);
    try {
      while (true) {
        final revision = _revision;
        final groups = await _api.groups();
        if (!_isCurrent(epoch)) return;
        final selected = state.selectedId ?? await _storedGroupId();
        if (!_isCurrent(epoch)) return;
        if (revision != _revision) continue;
        final known = groups.any((g) => g.id == selected);
        state = GroupsState(
          groups: groups,
          selectedId: known ? selected : groups.firstOrNull?.id,
          invites: state.invites,
        );
        return;
      }
    } on ApiException catch (e) {
      if (_isCurrent(epoch)) _emit(error: e);
    }
  }

  /// A failure keeps the invites already shown.
  Future<void> refreshInvites() async {
    if (!ref.mounted || !_ready) return;
    final epoch = _epoch;
    final revision = _inviteRevision;
    try {
      final invites = await _api.myInvites();
      if (_isCurrent(epoch) && revision == _inviteRevision) {
        _invitesReadFor = _userId;
        _setInvites(invites);
      }
    } on ApiException {
      // An expired session is handled by the interceptor.
    }
  }

  Future<String?> _storedGroupId() async {
    try {
      return await _session.readLastGroupId();
    } on Exception {
      // Unreadable storage only loses the remembered choice.
      return null;
    }
  }

  Future<void> _remember(String groupId) async {
    try {
      await _session.saveLastGroupId(groupId);
    } on Exception {
      // The choice still holds for this run.
    }
  }

  void _emit({required ApiException? error}) {
    state = GroupsState(
      groups: state.groups,
      selectedId: state.selectedId,
      invites: state.invites,
      error: error,
    );
  }

  void _setInvites(List<PhoneInviteForMe> invites) {
    state = GroupsState(
      groups: state.groups,
      selectedId: state.selectedId,
      invites: invites,
      error: state.error,
    );
  }

  void _setGroups(List<Group> groups, String? selectedId) {
    _revision++;
    state = GroupsState(
      groups: groups,
      selectedId: selectedId,
      invites: state.invites,
    );
  }

  Future<void> select(String groupId) async {
    final groups = state.groups;
    if (groups == null || !groups.any((g) => g.id == groupId)) return;
    _setGroups(groups, groupId);
    await _remember(groupId);
  }

  /// Takes a newer copy of a group already in the list.
  void replace(Group group) {
    final groups = state.groups;
    if (groups == null) return;
    _setGroups([
      for (final g in groups)
        if (g.id == group.id) group else g,
    ], state.selectedId);
  }

  /// Runs a call that makes the user a member, then opens that group. Returns
  /// its id, or null when the answer was dropped because the account changed.
  Future<String?> _enter(Future<Group> Function() call) async {
    final epoch = _epoch;
    final group = await call();
    if (!_isCurrent(epoch)) return null;
    final groups = state.groups ?? const <Group>[];
    final known = groups.any((g) => g.id == group.id);
    _setGroups([
      for (final g in groups)
        if (g.id == group.id) group else g,
      if (!known) group,
    ], group.id);
    await _remember(group.id);
    return group.id;
  }

  Future<String?> createGroup({
    required String name,
    required int myWeightPermille,
  }) => _enter(
    () => _api.createGroup(name: name, myWeightPermille: myWeightPermille),
  );

  Future<String?> joinWithCode(String code) =>
      _enter(() => _api.acceptInvite(code));

  Future<String?> acceptInvite(String inviteId) async {
    String? entered;
    await _answerInvite(inviteId, () async {
      entered = await _enter(() => _api.acceptMyInvite(inviteId));
    });
    return entered;
  }

  Future<void> declineInvite(String inviteId) =>
      _answerInvite(inviteId, () => _api.declineMyInvite(inviteId));

  Future<void> _answerInvite(
    String inviteId,
    Future<void> Function() answer,
  ) async {
    final epoch = _epoch;
    void drop() {
      if (!_isCurrent(epoch)) return;
      _inviteRevision++;
      _setInvites([
        for (final invite in state.invites)
          if (invite.id != inviteId) invite,
      ]);
    }

    try {
      await answer();
      drop();
    } on ApiException catch (e) {
      // Expired or revoked meanwhile.
      if (e.code == ApiErrorCode.invalidInvite) drop();
      rethrow;
    }
  }

  Future<void> leave(String groupId) async {
    final epoch = _epoch;
    await _api.leaveGroup(groupId);
    if (!_isCurrent(epoch)) return;
    final groups = [
      for (final g in state.groups ?? const <Group>[])
        if (g.id != groupId) g,
    ];
    final selected = state.selectedId == groupId
        ? groups.firstOrNull?.id
        : state.selectedId;
    _setGroups(groups, selected);
    if (selected != null) await _remember(selected);
  }
}
