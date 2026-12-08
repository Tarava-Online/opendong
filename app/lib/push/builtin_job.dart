/// The periodic background job of the built-in receiver (ADR-0013). It runs
/// without the app: no API client, no session, no token (a test checks the
/// imports).
library;

import 'dart:ui' show DartPluginRegistrant;

import 'package:flutter/widgets.dart';
import 'package:workmanager/workmanager.dart';

import '../storage/secure_key_value_store.dart';
import 'builtin_poller.dart';
import 'builtin_store.dart';
import 'push_plugins.dart';

const _taskName = 'dongino-push-poll';

/// Android runs periodic work no more often than this, and often later.
const _frequency = Duration(minutes: 15);

abstract interface class PushJobScheduler {
  /// Safe to call again: an existing job is kept.
  Future<void> schedule();

  Future<void> cancel();
}

class WorkmanagerScheduler implements PushJobScheduler {
  const WorkmanagerScheduler();

  @override
  Future<void> schedule() async {
    // Every time: an app update changes the callback the job starts.
    await Workmanager().initialize(builtInPushDispatcher);
    await Workmanager().registerPeriodicTask(
      _taskName,
      _taskName,
      frequency: _frequency,
      constraints: Constraints(networkType: NetworkType.connected),
      existingWorkPolicy: ExistingPeriodicWorkPolicy.keep,
    );
  }

  @override
  Future<void> cancel() => Workmanager().cancelByUniqueName(_taskName);
}

/// One run of the job. Without a stored subscription the job ends itself.
Future<void> runPushJob({
  required BuiltInPushStore store,
  required BuiltInPoller poller,
  required PushJobScheduler scheduler,
}) async {
  if (await store.read() == null) {
    await scheduler.cancel();
    return;
  }
  await poller.poll();
}

@pragma('vm:entry-point')
void builtInPushDispatcher() {
  Workmanager().executeTask((task, inputData) async {
    WidgetsFlutterBinding.ensureInitialized();
    DartPluginRegistrant.ensureInitialized();
    const store = BuiltInPushStore(FlutterSecureKeyValueStore());
    try {
      await runPushJob(
        store: store,
        poller: BuiltInPoller(store, LocalPushNotifications()),
        scheduler: const WorkmanagerScheduler(),
      );
    } on Object {
      // Storage was not readable: the next run tries again.
    }
    return true;
  });
}
