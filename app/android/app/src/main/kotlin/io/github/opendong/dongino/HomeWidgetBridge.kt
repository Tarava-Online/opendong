package io.github.opendong.dongino

import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

/** Hands the taps of [QuickExpenseWidget] to Dart (HomeWidgetPlatform). */
class HomeWidgetBridge(private val context: Context) {
    private var channel: MethodChannel? = null

    /** The category of the last tap, until Dart takes it. */
    private var tap: String? = null

    /**
     * Keeps the tap [intent] carries, if any. Any app may start the launcher activity, so this
     * only ever opens an empty form; Dart checks the category against its own list.
     */
    fun onIntent(intent: Intent?) {
        if (intent?.action != ACTION_QUICK_EXPENSE) return
        // Reopened from the recent apps: the tap was handled long ago.
        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return
        tap = intent.getStringExtra(EXTRA_CATEGORY).orEmpty()
        // Before Dart listens nobody answers; it asks for the tap when it starts.
        channel?.invokeMethod("tapped", null)
    }

    fun attach(messenger: BinaryMessenger) {
        channel = MethodChannel(messenger, "dongino/home_widget").also {
            it.setMethodCallHandler(::handle)
        }
    }

    fun detach() {
        channel?.setMethodCallHandler(null)
        channel = null
    }

    private fun handle(call: MethodCall, result: MethodChannel.Result) {
        val manager = AppWidgetManager.getInstance(context)
        when (call.method) {
            "takeTap" -> {
                result.success(tap)
                tap = null
            }
            "canPin" -> result.success(manager?.isRequestPinAppWidgetSupported == true)
            "pin" -> result.success(
                manager?.isRequestPinAppWidgetSupported == true &&
                    manager.requestPinAppWidget(
                        ComponentName(context, QuickExpenseWidget::class.java),
                        null,
                        null,
                    ),
            )
            else -> result.notImplemented()
        }
    }

    companion object {
        const val ACTION_QUICK_EXPENSE = "io.github.opendong.dongino.QUICK_EXPENSE"
        const val EXTRA_CATEGORY = "category"
    }
}
