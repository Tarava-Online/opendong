/// Starts and stops the Android service of instant mode (ADR-0013).
library;

import 'package:flutter/services.dart';

abstract interface class InstantService {
  /// Safe to call while it runs.
  Future<void> start();

  /// Safe to call while it does not run.
  Future<void> stop();
}

class AndroidInstantService implements InstantService {
  const AndroidInstantService();

  static const _channel = MethodChannel('dongino/instant_push');

  @override
  Future<void> start() => _channel.invokeMethod<void>('start');

  @override
  Future<void> stop() => _channel.invokeMethod<void>('stop');
}
