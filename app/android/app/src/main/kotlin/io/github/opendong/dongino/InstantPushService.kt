package io.github.opendong.dongino

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import io.flutter.FlutterInjector
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.embedding.engine.dart.DartExecutor
import io.flutter.plugin.common.MethodChannel

/**
 * Keeps the process alive for the open connection of instant notifications (ADR-0013). The
 * connection itself is Dart code (instant_main.dart), in an engine without a screen.
 *
 * Everything here runs on the main thread.
 */
class InstantPushService : Service() {
    private var engine: FlutterEngine? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        starting = false
        running = true
        // Before anything else: Android allows a started service only seconds to do this.
        if (!enterForeground()) {
            stopSelf()
            return START_NOT_STICKY
        }
        // Switched off while the start was on its way, or a restart nobody wants.
        if (!isOn(this)) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (engine == null) engine = startEngine()
        return START_STICKY
    }

    private fun enterForeground(): Boolean =
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                startForeground(
                    NOTIFICATION_ID,
                    notification(),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
                )
            } else {
                startForeground(NOTIFICATION_ID, notification())
            }
            true
        } catch (e: IllegalStateException) {
            // ForegroundServiceStartNotAllowedException (Android 12+) is one of these.
            false
        } catch (e: SecurityException) {
            false
        }

    private fun notification(): Notification {
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(
                CHANNEL_ID,
                "اتصال فوری اعلان‌ها",
                NotificationManager.IMPORTANCE_LOW,
            ).apply { setShowBadge(false) },
        )
        val open = packageManager.getLaunchIntentForPackage(packageName)?.let {
            PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE)
        }
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentText("دونگینو برای اعلان فوری متصل است")
            .setContentIntent(open)
            .setOngoing(true)
            .setShowWhen(false)
            .build()
    }

    private fun startEngine(): FlutterEngine {
        val loader = FlutterInjector.instance().flutterLoader()
        loader.startInitialization(applicationContext)
        loader.ensureInitializationComplete(applicationContext, null)
        val engine = FlutterEngine(applicationContext)
        MethodChannel(engine.dartExecutor.binaryMessenger, "dongino/instant_push_service")
            .setMethodCallHandler { call, result ->
                if (call.method == "done") {
                    result.success(null)
                    stopSelf()
                } else {
                    result.notImplemented()
                }
            }
        engine.dartExecutor.executeDartEntrypoint(
            DartExecutor.DartEntrypoint(
                loader.findAppBundlePath(),
                "package:dongino/push/instant_main.dart",
                "instantPushMain",
            ),
        )
        return engine
    }

    override fun onDestroy() {
        running = false
        engine?.destroy()
        engine = null
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL_ID = "instant"

        // Apart from the ids of the push notifications (push_plugins.dart).
        private const val NOTIFICATION_ID = 1000
        private const val PREFS = "dongino_instant_push"
        private const val KEY_ON = "on"

        private var running = false
        private var starting = false

        private fun prefs(context: Context) =
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

        fun isOn(context: Context): Boolean = prefs(context).getBoolean(KEY_ON, false)

        fun start(context: Context) {
            prefs(context).edit().putBoolean(KEY_ON, true).apply()
            launch(context)
        }

        fun launch(context: Context) {
            val intent = Intent(context, InstantPushService::class.java)
            try {
                context.startForegroundService(intent)
                if (!running) starting = true
            } catch (e: IllegalStateException) {
                // Not allowed from the background now; tried again when the app is opened.
            } catch (e: SecurityException) {
                // The same.
            }
        }

        fun stop(context: Context) {
            prefs(context).edit().putBoolean(KEY_ON, false).apply()
            // Stopping a service that has not reached startForeground() yet crashes the app. It
            // sees the cleared flag when it gets there and stops itself.
            if (starting) return
            context.stopService(Intent(context, InstantPushService::class.java))
            // Its onDestroy() comes later: a start before then is a new service on its way.
            running = false
        }
    }
}
