// Spike for DONG-84 (T0), never merged: does a 15 minute background job run
// with the app closed and after a reboot?
import 'package:flutter/widgets.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:workmanager/workmanager.dart';

const _task = 'dongino-spike-poll';

@pragma('vm:entry-point')
void spikeDispatcher() {
  Workmanager().executeTask((task, inputData) async {
    WidgetsFlutterBinding.ensureInitialized();
    final plugin = FlutterLocalNotificationsPlugin();
    await plugin.initialize(
      settings: const InitializationSettings(
        android: AndroidInitializationSettings('ic_notification'),
      ),
    );
    final now = DateTime.now();
    String two(int v) => v.toString().padLeft(2, '0');
    await plugin.show(
      // One entry per run, so the history of runs stays visible.
      id: now.millisecondsSinceEpoch ~/ 60000,
      title: 'spike',
      body: 'spike job ran ${two(now.hour)}:${two(now.minute)}',
      notificationDetails: const NotificationDetails(
        android: AndroidNotificationDetails('spike', 'Spike'),
      ),
    );
    return true;
  });
}

Future<void> startSpikeJob() async {
  await FlutterLocalNotificationsPlugin()
      .resolvePlatformSpecificImplementation<
        AndroidFlutterLocalNotificationsPlugin
      >()
      ?.requestNotificationsPermission();
  await Workmanager().initialize(spikeDispatcher);
  await Workmanager().registerPeriodicTask(
    _task,
    _task,
    frequency: const Duration(minutes: 15),
    constraints: Constraints(networkType: NetworkType.connected),
    existingWorkPolicy: ExistingPeriodicWorkPolicy.keep,
  );
}
