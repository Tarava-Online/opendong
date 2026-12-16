package io.github.opendong.dongino

import android.content.Intent
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private var location: LocationFetcher? = null
    private var files: SharedFiles? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        // The "my location" of the map picker (userLocationProvider in Dart).
        val location = LocationFetcher(this).also { location = it }
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "dongino/location")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "getCurrent" -> location.current(result)
                    "cancel" -> {
                        location.cancel()
                        result.success(null)
                    }
                    else -> result.notImplemented()
                }
            }
        // Store billing: registers a channel in the bazaar flavor, does nothing elsewhere.
        BillingBridge.attach(this, flutterEngine)
        // The shared files of events (FilePlatform in Dart).
        val files = SharedFiles(this).also { files = it }
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "dongino/shared_files")
            .setMethodCallHandler { call, result -> files.handle(call, result) }
        // Instant notifications (InstantService in Dart).
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "dongino/instant_push")
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "start" -> {
                        InstantPushService.start(applicationContext)
                        result.success(null)
                    }
                    "stop" -> {
                        InstantPushService.stop(applicationContext)
                        result.success(null)
                    }
                    else -> result.notImplemented()
                }
            }
        // FLAG_SECURE for the screens that show account details (SecureWindow in Dart).
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "dongino/secure_window")
            .setMethodCallHandler { call, result ->
                val secure = call.arguments as? Boolean
                if (call.method != "setSecure" || secure == null) {
                    result.notImplemented()
                    return@setMethodCallHandler
                }
                if (secure) {
                    window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                } else {
                    window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
                }
                result.success(null)
            }
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        location?.cancel()
        location = null
        BillingBridge.detach()
        files?.cancel()
        files = null
        super.cleanUpFlutterEngine(flutterEngine)
    }

    // The store's purchase screen and the file picker both answer through the activity result.
    @Deprecated("The store's purchase screen and the file picker answer through the activity result.")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (files?.onActivityResult(requestCode, resultCode, data) == true) return
        if (!BillingBridge.onActivityResult(requestCode, resultCode, data)) {
            @Suppress("DEPRECATION")
            super.onActivityResult(requestCode, resultCode, data)
        }
    }

    override fun onDestroy() {
        // Does nothing when the engine was already cleaned up.
        location?.cancel()
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        location?.onPermissionResult(requestCode, grantResults)
        files?.onRequestPermissionsResult(requestCode)
    }
}
