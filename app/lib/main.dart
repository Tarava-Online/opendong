import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app.dart';
import 'push/push_background.dart';
import 'push/push_platform.dart';
import 'push/spike_job.dart';

void main(List<String> args) {
  WidgetsFlutterBinding.ensureInitialized();
  final push = createPushPlatform();
  // Sets the message callbacks; registers nothing.
  unawaited(push.distributor.start().catchError((Object _) {}));
  // Started only to deliver a push: no app, so nothing reads the session.
  if (isPushBackgroundStart(args)) return;
  runApp(
    ProviderScope(
      overrides: [pushPlatformProvider.overrideWithValue(push)],
      child: const DonginoApp(),
    ),
  );
  // Spike only (DONG-84 T0).
  unawaited(startSpikeJob().catchError((Object _) {}));
}
