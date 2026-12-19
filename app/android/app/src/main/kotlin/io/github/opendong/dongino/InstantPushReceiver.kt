package io.github.opendong.dongino

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Brings the connection of instant notifications back after a reboot or an app update. */
class InstantPushReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED ->
                if (InstantPushService.isOn(context)) InstantPushService.launch(context)
        }
    }
}
