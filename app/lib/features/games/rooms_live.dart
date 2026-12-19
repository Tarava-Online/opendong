import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../games/games_api.dart';
import '../../games/games_providers.dart';
import '../../games/rooms_controller.dart';

/// Keeps `openRoomsProvider` of a group fresh by a long poll, and only while
/// the games home is in front: it stops when another screen covers it (a
/// room, the setup page) and when the app is paused. The server allows few
/// waiting requests per user, and the room screen needs one.
///
/// It draws nothing.
class RoomsLive extends ConsumerStatefulWidget {
  const RoomsLive({required this.groupId, super.key});

  final String groupId;

  @override
  ConsumerState<RoomsLive> createState() => _RoomsLiveState();
}

class _RoomsLiveState extends ConsumerState<RoomsLive>
    with WidgetsBindingObserver {
  late final RoomsListController _controller;
  bool _foreground = true;
  bool _visible = true;

  /// The first list has come (or failed).
  bool _ready = false;
  bool _first = true;

  OpenRoomsNotifier get _notifier =>
      ref.read(openRoomsProvider(widget.groupId).notifier);

  @override
  void initState() {
    super.initState();
    _controller = RoomsListController(
      repository: ref.read(gamesRepositoryProvider),
      groupId: widget.groupId,
      onAnswer: _onAnswer,
    );
    WidgetsBinding.instance.addObserver(this);
  }

  void _onAnswer(RoomsAnswer answer) {
    if (mounted) _notifier.apply(answer);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // False while a route above covers this one.
    _visible = TickerMode.valuesOf(context).enabled;
    _sync();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    switch (state) {
      case AppLifecycleState.resumed:
        _foreground = true;
      case AppLifecycleState.paused ||
          AppLifecycleState.hidden ||
          AppLifecycleState.detached:
        _foreground = false;
      case AppLifecycleState.inactive:
        return;
    }
    _sync();
  }

  void _sync() {
    // The provider reads the first list itself; the poll starts after it.
    final run = _foreground && _visible && _ready;
    if (run && !_controller.active) {
      // The first list is the provider's own; a restart reads afresh.
      final token = _first ? _notifier.token : null;
      _first = false;
      _controller.start(token: token);
    } else if (!run && _controller.active) {
      _controller.stop();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final ready = ref.watch(
      openRoomsProvider(widget.groupId).select((v) => v.hasValue || v.hasError),
    );
    if (ready != _ready) {
      _ready = ready;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _sync();
      });
    }
    return const SizedBox.shrink();
  }
}
