package io.github.opendong.dongino

import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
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
}
