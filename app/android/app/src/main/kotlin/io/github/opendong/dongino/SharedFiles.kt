package io.github.opendong.dongino

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.ContentValues
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.media.ExifInterface
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.provider.OpenableColumns
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.text.Normalizer
import java.util.UUID
import java.util.concurrent.Executors
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * The shared files of events (ADR-0009), the parts that need the platform (`FilePlatform` in
 * Dart): picking photos with their place of capture, downscaling them without losing it, and
 * saving to, finding in and opening from MediaStore.
 *
 * Channel calls arrive on the main thread; file work runs on one background thread and every
 * result is answered on the main thread, exactly once. Nothing is logged.
 */
class SharedFiles(private val activity: Activity) {
    private val handler = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private var picking: MethodChannel.Result? = null
    private var pickingLocation = false
    private var asking: MethodChannel.Result? = null

    fun handle(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "pickPhotos" -> pickPhotos(call.argument<Boolean>("withLocation") == true, result)
            "preparePhoto" -> {
                val path = call.argument<String>("path") ?: return result.notImplemented()
                background(result, "unsupported_image") {
                    preparePhoto(path, call.argument<Boolean>("removeLocation") == true)
                }
            }
            "ensureSavePermission" -> ensureSavePermission(result)
            "save" -> {
                val path = call.argument<String>("path")
                val name = call.argument<String>("name")
                val mimeType = call.argument<String>("mimeType")
                val collection = call.argument<String>("collection")
                if (path == null || name == null || mimeType == null || collection == null) {
                    return result.notImplemented()
                }
                save(File(path), name, mimeType, collection, result)
            }
            "exists" -> {
                val uri = call.argument<String>("uri") ?: return result.notImplemented()
                background(result, "exists_failed") { exists(Uri.parse(uri)) }
            }
            "open" -> {
                val uri = call.argument<String>("uri")
                val mimeType = call.argument<String>("mimeType")
                if (uri == null || mimeType == null) return result.notImplemented()
                result.success(open(Uri.parse(uri), mimeType))
            }
            else -> result.notImplemented()
        }
    }

    /** The screen is gone: release whoever waits. */
    fun cancel() {
        picking?.success(emptyList<Any>())
        picking = null
        asking?.success(false)
        asking = null
    }

    fun onRequestPermissionsResult(requestCode: Int) {
        when (requestCode) {
            // Without it the photos are still picked, only without their place.
            REQUEST_MEDIA_LOCATION -> if (picking != null) launchPicker()
            REQUEST_WRITE -> {
                asking?.success(granted(Manifest.permission.WRITE_EXTERNAL_STORAGE))
                asking = null
            }
        }
    }

    /** True when the result belonged to the photo picker. */
    fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean {
        if (requestCode != REQUEST_PICK) return false
        val result = picking ?: return true
        picking = null
        val uris = mutableListOf<Uri>()
        if (resultCode == Activity.RESULT_OK && data != null) {
            val clip = data.clipData
            if (clip != null) {
                for (i in 0 until clip.itemCount) uris.add(clip.getItemAt(i).uri)
            } else {
                data.data?.let { uris.add(it) }
            }
        }
        val withLocation = pickingLocation
        background(result, "pick_failed") { uris.map { copyPicked(it, withLocation) } }
        return true
    }

    private fun granted(permission: String): Boolean =
        activity.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    private fun background(result: MethodChannel.Result, error: String, work: () -> Any?) {
        worker.execute {
            try {
                val value = work()
                handler.post { result.success(value) }
            } catch (_: Exception) {
                // The message may name a file or an address: only the code is passed on.
                handler.post { result.error(error, null, null) }
            } catch (_: OutOfMemoryError) {
                handler.post { result.error(error, null, null) }
            }
        }
    }

    // ---- picking ----

    private fun pickPhotos(withLocation: Boolean, result: MethodChannel.Result) {
        if (picking != null) {
            result.success(emptyList<Any>())
            return
        }
        picking = result
        pickingLocation = withLocation
        // Android 10+ removes the place of capture from media without this permission.
        if (withLocation && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q &&
            !granted(Manifest.permission.ACCESS_MEDIA_LOCATION)
        ) {
            activity.requestPermissions(
                arrayOf(Manifest.permission.ACCESS_MEDIA_LOCATION),
                REQUEST_MEDIA_LOCATION,
            )
        } else {
            launchPicker()
        }
    }

    private fun launchPicker() {
        // Not the photo picker: it always removes the place of capture.
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE)
            .setType("image/*")
            .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
        try {
            activity.startActivityForResult(intent, REQUEST_PICK)
        } catch (_: ActivityNotFoundException) {
            picking?.error("pick_failed", null, null)
            picking = null
        }
    }

    private fun newWorkDir(): File =
        File(activity.cacheDir, "shared_files/${UUID.randomUUID()}").apply { mkdirs() }

    /** A copy in the app cache. An unreadable pick has an empty path. */
    private fun copyPicked(uri: Uri, withLocation: Boolean): Map<String, String> {
        var name = "photo"
        var path = ""
        try {
            activity.contentResolver
                .query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                ?.use { if (it.moveToFirst()) it.getString(0)?.let { value -> name = value } }
            // The name is untrusted: it is only a label, never part of the path.
            val copy = File(newWorkDir(), "photo")
            val input = (if (withLocation) original(uri) else null)
                ?: activity.contentResolver.openInputStream(uri)
            if (input != null) {
                input.use { source -> copy.outputStream().use { source.copyTo(it) } }
                path = copy.path
            }
        } catch (_: Exception) {
            // Reported to the user as a photo that could not be read.
        }
        return mapOf("path" to path, "name" to name)
    }

    /** The unredacted bytes of a media document; null when there is no way to them. */
    private fun original(uri: Uri): InputStream? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return null
        if (!granted(Manifest.permission.ACCESS_MEDIA_LOCATION)) return null
        return try {
            val media = MediaStore.getMediaUri(activity, uri) ?: return null
            activity.contentResolver.openInputStream(MediaStore.setRequireOriginal(media))
        } catch (_: Exception) {
            // Not a media document, or not readable this way.
            null
        }
    }

    // ---- downscaling ----

    /**
     * [path] itself when it is not an image or already within the limits; otherwise a new JPEG
     * of at most [MAX_SIDE] pixels, upright, with the place and time of capture of the original
     * and no other metadata. With [removeLocation] every image becomes such a JPEG, without the
     * place.
     */
    private fun preparePhoto(path: String, removeLocation: Boolean): String {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, bounds)
        val type = bounds.outMimeType
        val heif = type == "image/heif" || type == "image/heic"
        val accepted = type == "image/jpeg" || type == "image/png" || type == "image/webp"
        if (!accepted && !heif) return path
        val longer = max(bounds.outWidth, bounds.outHeight)
        if (longer <= 0) throw IOException()
        if (!removeLocation && accepted && longer <= MAX_SIDE && File(path).length() <= MAX_BYTES) return path

        var sample = 1
        while (longer / (sample * 2) >= MAX_SIDE) sample *= 2
        val decoded = BitmapFactory.decodeFile(
            path,
            BitmapFactory.Options().apply { inSampleSize = sample },
        ) ?: throw IOException()

        val source = try {
            ExifInterface(path)
        } catch (_: IOException) {
            null
        }
        val matrix = Matrix()
        val side = max(decoded.width, decoded.height)
        if (side > MAX_SIDE) {
            val scale = MAX_SIDE.toFloat() / side
            matrix.postScale(scale, scale)
        }
        // The HEIF decoder has already turned the picture.
        if (!heif) {
            when (source?.getAttributeInt(ExifInterface.TAG_ORIENTATION, 1)) {
                2 -> matrix.postScale(-1f, 1f)
                3 -> matrix.postRotate(180f)
                4 -> matrix.postScale(1f, -1f)
                5 -> {
                    matrix.postRotate(90f)
                    matrix.postScale(-1f, 1f)
                }
                6 -> matrix.postRotate(90f)
                7 -> {
                    matrix.postRotate(270f)
                    matrix.postScale(-1f, 1f)
                }
                8 -> matrix.postRotate(270f)
            }
        }
        val area = RectF(0f, 0f, decoded.width.toFloat(), decoded.height.toFloat())
        matrix.mapRect(area)
        matrix.postTranslate(-area.left, -area.top)
        val output = Bitmap.createBitmap(
            max(1, area.width().roundToInt()),
            max(1, area.height().roundToInt()),
            Bitmap.Config.ARGB_8888,
        )
        val canvas = Canvas(output)
        // JPEG has no transparency.
        canvas.drawColor(Color.WHITE)
        canvas.drawBitmap(decoded, matrix, Paint(Paint.FILTER_BITMAP_FLAG))
        decoded.recycle()

        val file = File(newWorkDir(), "photo.jpg")
        FileOutputStream(file).use {
            if (!output.compress(Bitmap.CompressFormat.JPEG, 90, it)) throw IOException()
        }
        output.recycle()
        if (source != null) {
            val target = ExifInterface(file.path)
            for (tag in KEPT_TAGS) {
                if (removeLocation && tag.startsWith("GPS")) continue
                source.getAttribute(tag)?.let { target.setAttribute(tag, it) }
            }
            target.setAttribute(ExifInterface.TAG_ORIENTATION, "1")
            target.saveAttributes()
        }
        return file.path
    }

    // ---- saving ----

    private fun ensureSavePermission(result: MethodChannel.Result) {
        // Android 10+ lets an app add its own files to MediaStore without any permission.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q ||
            granted(Manifest.permission.WRITE_EXTERNAL_STORAGE)
        ) {
            result.success(true)
            return
        }
        if (asking != null) {
            result.success(false)
            return
        }
        asking = result
        activity.requestPermissions(
            arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE),
            REQUEST_WRITE,
        )
    }

    private fun directory(collection: String): String = when (collection) {
        "pictures" -> Environment.DIRECTORY_PICTURES
        "music" -> Environment.DIRECTORY_MUSIC
        else -> Environment.DIRECTORY_DOWNLOADS
    }

    /** Answers with the content URI of the saved item. [name] is already sanitised. */
    private fun save(
        source: File,
        name: String,
        mimeType: String,
        collection: String,
        result: MethodChannel.Result,
    ) {
        val safe = Normalizer.normalize(name, Normalizer.Form.NFC)
            .replace('/', '_')
            .replace('\\', '_')
            .trimStart('.')
            .ifEmpty { "file" }
        val type = mimeType.substringBefore(';').trim()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            background(result, "save_failed") { insert(source, safe, type, collection) }
            return
        }
        worker.execute {
            try {
                val target = copyToPublic(source, safe, collection)
                MediaScannerConnection.scanFile(
                    activity.applicationContext,
                    arrayOf(target.path),
                    arrayOf(type),
                ) { _, uri ->
                    handler.post {
                        if (uri == null) {
                            result.error("save_failed", null, null)
                        } else {
                            result.success(uri.toString())
                        }
                    }
                }
            } catch (_: Exception) {
                handler.post { result.error("save_failed", null, null) }
            }
        }
    }

    private fun insert(source: File, name: String, type: String, collection: String): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) throw IOException()
        val volume = MediaStore.VOLUME_EXTERNAL_PRIMARY
        val table = when (collection) {
            "pictures" -> MediaStore.Images.Media.getContentUri(volume)
            "music" -> MediaStore.Audio.Media.getContentUri(volume)
            else -> MediaStore.Downloads.getContentUri(volume)
        }
        val resolver = activity.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, type)
            put(MediaStore.MediaColumns.RELATIVE_PATH, "${directory(collection)}/$FOLDER")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(table, values) ?: throw IOException()
        try {
            val stream = resolver.openOutputStream(uri) ?: throw IOException()
            stream.use { output -> source.inputStream().use { it.copyTo(output) } }
            val done = ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }
            resolver.update(uri, done, null, null)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
        return uri.toString()
    }

    /** Before Android 10: a file of its own in the public folder, never over another one. */
    private fun copyToPublic(source: File, name: String, collection: String): File {
        @Suppress("DEPRECATION")
        val parent = File(Environment.getExternalStoragePublicDirectory(directory(collection)), FOLDER)
        if (!parent.isDirectory && !parent.mkdirs()) throw IOException()
        val dot = name.lastIndexOf('.')
        val stem = if (dot > 0) name.substring(0, dot) else name
        val extension = if (dot > 0) name.substring(dot) else ""
        var target = File(parent, name)
        var number = 1
        while (!target.createNewFile()) {
            target = File(parent, "$stem (${number++})$extension")
        }
        try {
            source.inputStream().use { input -> target.outputStream().use { input.copyTo(it) } }
        } catch (e: IOException) {
            target.delete()
            throw e
        }
        return target
    }

    // ---- finding and opening ----

    private fun exists(uri: Uri): Boolean {
        if (uri.scheme != "content") return false
        @Suppress("DEPRECATION")
        val data = MediaStore.MediaColumns.DATA
        val columns = mutableListOf(MediaStore.MediaColumns._ID)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            columns.add(MediaStore.MediaColumns.IS_TRASHED)
        } else if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            columns.add(data)
        }
        return try {
            val resolver = activity.contentResolver
            val listed = resolver.query(uri, columns.toTypedArray(), null, null, null)?.use {
                when {
                    !it.moveToFirst() -> false
                    Build.VERSION.SDK_INT >= Build.VERSION_CODES.R -> it.getInt(1) == 0
                    Build.VERSION.SDK_INT < Build.VERSION_CODES.Q ->
                        it.getString(1)?.let { path -> File(path).exists() } ?: false
                    else -> true
                }
            } ?: false
            // A row may outlive its file.
            if (listed) resolver.openFileDescriptor(uri, "r")?.close()
            listed
        } catch (_: SecurityException) {
            // Not allowed to look: never download a second copy on a guess.
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun open(uri: Uri, mimeType: String): Boolean {
        if (uri.scheme != "content") return false
        val intent = Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, mimeType.substringBefore(';').trim())
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        return try {
            activity.startActivity(intent)
            true
        } catch (_: ActivityNotFoundException) {
            false
        } catch (_: SecurityException) {
            false
        }
    }

    companion object {
        private const val REQUEST_PICK = 4210
        private const val REQUEST_MEDIA_LOCATION = 4211
        private const val REQUEST_WRITE = 4212
        private const val MAX_SIDE = 2560
        private const val MAX_BYTES = 20L * 1024 * 1024
        private const val FOLDER = "Dongino"

        /** Where and when (ADR-0009). Literal names: older Android has no constants for some. */
        private val KEPT_TAGS = listOf(
            "DateTime",
            "DateTimeOriginal",
            "DateTimeDigitized",
            "OffsetTime",
            "OffsetTimeOriginal",
            "OffsetTimeDigitized",
            "SubSecTime",
            "SubSecTimeOriginal",
            "SubSecTimeDigitized",
            "GPSVersionID",
            "GPSLatitudeRef",
            "GPSLatitude",
            "GPSLongitudeRef",
            "GPSLongitude",
            "GPSAltitudeRef",
            "GPSAltitude",
            "GPSTimeStamp",
            "GPSDateStamp",
            "GPSSatellites",
            "GPSStatus",
            "GPSMeasureMode",
            "GPSDOP",
            "GPSSpeedRef",
            "GPSSpeed",
            "GPSTrackRef",
            "GPSTrack",
            "GPSImgDirectionRef",
            "GPSImgDirection",
            "GPSMapDatum",
            "GPSDestLatitudeRef",
            "GPSDestLatitude",
            "GPSDestLongitudeRef",
            "GPSDestLongitude",
            "GPSDestBearingRef",
            "GPSDestBearing",
            "GPSDestDistanceRef",
            "GPSDestDistance",
            "GPSProcessingMethod",
            "GPSAreaInformation",
            "GPSDifferential",
        )
    }
}
