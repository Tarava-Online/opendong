package io.github.opendong.dongino

import android.app.Activity
import android.content.Intent
import io.flutter.embedding.engine.FlutterEngine

/**
 * The foss and play builds have no store billing (ADR-0011): nothing is
 * registered, so every call of the Dart side ends as "not available". The
 * `bazaar` flavor has its own BillingBridge with Poolakey.
 */
object BillingBridge {
    fun attach(activity: Activity, engine: FlutterEngine) = Unit

    fun detach() = Unit

    fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean = false
}
