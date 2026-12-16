import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Changes when the app comes back to the front, and every minute while it is
/// there: the moment to look for news that nothing announces.
final foregroundTickProvider = NotifierProvider<ForegroundTick, int>(
  ForegroundTick.new,
);

class ForegroundTick extends Notifier<int> {
  static const interval = Duration(minutes: 1);

  Timer? _timer;

  @override
  int build() {
    final lifecycle = AppLifecycleListener(
      onResume: () {
        _start();
        state++;
      },
      onHide: () => _timer?.cancel(),
    );
    ref.onDispose(() {
      _timer?.cancel();
      lifecycle.dispose();
    });
    _start();
    return 0;
  }

  void _start() {
    _timer?.cancel();
    _timer = Timer.periodic(interval, (_) => state++);
  }
}
