package io.github.opendong.dongino

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import io.flutter.plugin.common.MethodChannel

/**
 * One position of the phone for the map picker, with the platform LocationManager only (no
 * Google Play services, so the foss flavor can use it).
 *
 * Used on the main thread. Calls made while one is running join it. Every result is answered
 * exactly once, and nothing listens after an answer, [cancel] or the timeout. The position is
 * not stored or logged.
 *
 * Only the approximate permission is held. Android then gives a new position at most every ten
 * minutes, and before Android 12 the network is the only source. So a position of some minutes
 * ago is as good as a new one, and when none comes, an older one is given, marked as "older".
 */
class LocationFetcher(private val activity: Activity) {
    private val handler = Handler(Looper.getMainLooper())
    private val waiting = mutableListOf<MethodChannel.Result>()
    private var manager: LocationManager? = null
    private var listener: LocationListener? = null
    private val timeout = Runnable {
        finish(manager?.let { olderFix(it) } ?: status("unavailable"))
    }

    fun current(result: MethodChannel.Result) {
        waiting.add(result)
        if (waiting.size > 1) return
        if (permitted()) {
            locate()
        } else {
            // Approximate position only: it is enough to centre the map.
            activity.requestPermissions(
                arrayOf(Manifest.permission.ACCESS_COARSE_LOCATION),
                REQUEST_CODE,
            )
        }
    }

    fun onPermissionResult(requestCode: Int, grantResults: IntArray) {
        // Nobody waits any more after a cancel; a running fix needs no second start.
        if (requestCode != REQUEST_CODE || waiting.isEmpty() || listener != null) return
        when {
            permitted() -> locate()
            // An interrupted request, not an answer of the user.
            grantResults.isEmpty() -> finish(status("unavailable"))
            else -> finish(status("denied"))
        }
    }

    /** The screen is gone: stop listening and release whoever waits. */
    fun cancel() = finish(status("unavailable"))

    private fun granted(permission: String): Boolean =
        activity.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    private fun permitted(): Boolean =
        granted(Manifest.permission.ACCESS_COARSE_LOCATION)

    // The permission is checked by the callers; a revocation in between is caught.
    @SuppressLint("MissingPermission")
    private fun locate() {
        val manager = activity.getSystemService(Context.LOCATION_SERVICE) as? LocationManager
        if (manager == null) {
            finish(status("unavailable"))
            return
        }
        if (!locationEnabled(manager)) {
            finish(status("disabled"))
            return
        }
        val providers = providers(manager)
        val recent = lastFix(manager, RECENT_NANOS)
        if (recent != null) {
            finish(position(recent))
            return
        }
        // An object, not a lambda: before Android 11 the other methods have no default.
        val listener = object : LocationListener {
            override fun onLocationChanged(location: Location) = finish(position(location))

            @Deprecated("Called before Android 10")
            override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}

            override fun onProviderEnabled(provider: String) {}

            override fun onProviderDisabled(provider: String) {}
        }
        this.manager = manager
        this.listener = listener
        var listening = false
        for (provider in providers) {
            try {
                manager.requestLocationUpdates(provider, 0L, 0f, listener, Looper.getMainLooper())
                listening = true
            } catch (_: SecurityException) {
                // This provider needs more than what was granted.
            } catch (_: IllegalArgumentException) {
                // The provider went away.
            }
        }
        if (listening) {
            handler.postDelayed(timeout, TIMEOUT_MS)
        } else {
            finish(olderFix(manager) ?: status("no_provider"))
        }
    }

    private fun locationEnabled(manager: LocationManager): Boolean =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            manager.isLocationEnabled
        } else {
            @Suppress("DEPRECATION")
            Settings.Secure.getInt(
                activity.contentResolver,
                Settings.Secure.LOCATION_MODE,
                Settings.Secure.LOCATION_MODE_OFF,
            ) != Settings.Secure.LOCATION_MODE_OFF
        }

    /** The enabled providers the granted permission may use. */
    private fun providers(manager: LocationManager): List<String> {
        val wanted = mutableListOf<String>()
        // Android's own fused provider, not the one of Play services.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            wanted.add(LocationManager.FUSED_PROVIDER)
        }
        wanted.add(LocationManager.NETWORK_PROVIDER)
        // Before Android 12 the GPS provider refuses the coarse permission.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            wanted.add(LocationManager.GPS_PROVIDER)
        }
        val present = manager.allProviders
        return wanted.filter { it in present && manager.isProviderEnabled(it) }
    }

    private fun olderFix(manager: LocationManager): Map<String, Any>? =
        lastFix(manager, OLDER_NANOS)?.let { position(it) + ("older" to true) }

    /** The newest position Android still has, from any source that may be read. */
    @SuppressLint("MissingPermission")
    private fun lastFix(manager: LocationManager, maxAgeNanos: Long): Location? {
        val now = SystemClock.elapsedRealtimeNanos()
        return manager.allProviders
            .mapNotNull {
                try {
                    manager.getLastKnownLocation(it)
                } catch (_: SecurityException) {
                    // This provider needs more than what was granted.
                    null
                } catch (_: IllegalArgumentException) {
                    // The provider went away.
                    null
                }
            }
            .filter { now - it.elapsedRealtimeNanos <= maxAgeNanos }
            .maxByOrNull { it.elapsedRealtimeNanos }
    }

    private fun finish(answer: Map<String, Any>) {
        handler.removeCallbacks(timeout)
        listener?.let { manager?.removeUpdates(it) }
        listener = null
        manager = null
        val results = waiting.toList()
        waiting.clear()
        for (result in results) result.success(answer)
    }

    private fun status(status: String): Map<String, Any> = mapOf("status" to status)

    private fun position(location: Location): Map<String, Any> = mapOf(
        "status" to "ok",
        "latitude" to location.latitude,
        "longitude" to location.longitude,
    )

    companion object {
        private const val REQUEST_CODE = 4201
        private const val TIMEOUT_MS = 30_000L
        private const val MINUTE_NANOS = 60L * 1_000_000_000
        private const val RECENT_NANOS = 15 * MINUTE_NANOS
        private const val OLDER_NANOS = 24 * 60 * MINUTE_NANOS
    }
}
