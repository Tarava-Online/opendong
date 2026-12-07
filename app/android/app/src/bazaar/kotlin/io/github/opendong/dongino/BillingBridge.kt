package io.github.opendong.dongino

import android.app.Activity
import android.content.Intent
import androidx.activity.result.ActivityResultRegistry
import androidx.activity.result.contract.ActivityResultContract
import androidx.core.app.ActivityOptionsCompat
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import ir.cafebazaar.poolakey.Connection
import ir.cafebazaar.poolakey.Payment
import ir.cafebazaar.poolakey.config.PaymentConfiguration
import ir.cafebazaar.poolakey.config.SecurityCheck
import ir.cafebazaar.poolakey.entity.PurchaseInfo
import ir.cafebazaar.poolakey.entity.PurchaseState
import ir.cafebazaar.poolakey.request.PurchaseRequest

/**
 * Cafe Bazaar billing through Poolakey (ADR-0011), for the `bazaar` flavor only.
 * The Dart side is ChannelBillingClient; the channel name must match.
 *
 * The purchase token is a credential: it is handed to Dart in the result of
 * `purchase` and `ownedPurchases` and goes nowhere else. Nothing here logs,
 * stores or puts it in an error message; errors cross the channel as a code.
 */
object BillingBridge {
    /** The only products this app sells (ADR-0011); anything else is refused. */
    val knownSkus = setOf("chat_unlock", "media_30d", "media_90d", "media_180d", "media_365d")

    /** The server's limit for an intent payload (server/app/billing/schemas.py). */
    const val MAX_PAYLOAD = 256

    /** Printable ASCII only, 1..MAX_PAYLOAD characters. */
    fun validPayload(payload: String): Boolean =
        payload.length in 1..MAX_PAYLOAD && payload.all { it.code in 0x20..0x7e }

    private var bridge: Bridge? = null

    fun attach(activity: Activity, engine: FlutterEngine) {
        bridge?.close()
        bridge = Bridge(activity).also { b ->
            MethodChannel(engine.dartExecutor.binaryMessenger, "dongino/billing")
                .setMethodCallHandler(b::onCall)
        }
    }

    fun detach() {
        bridge?.close()
        bridge = null
    }

    fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean =
        bridge?.registry?.dispatchResult(requestCode, resultCode, data) ?: false
}

/** Sends the result of Poolakey's purchase screen to the registry Poolakey asked for. */
private class ActivityRegistry(private val activity: Activity) : ActivityResultRegistry() {
    override fun <I, O> onLaunch(
        requestCode: Int,
        contract: ActivityResultContract<I, O>,
        input: I,
        options: ActivityOptionsCompat?,
    ) {
        activity.startActivityForResult(
            contract.createIntent(activity, input),
            requestCode,
            options?.toBundle(),
        )
    }
}

/** A channel result that can be answered only once (a store callback may fire twice). */
private class Once(private val result: MethodChannel.Result) {
    private var done = false

    fun success(value: Any?) {
        if (!done) {
            done = true
            result.success(value)
        }
    }

    fun error(code: String) {
        if (!done) {
            done = true
            result.error(code, null, null)
        }
    }
}

private class Bridge(private val activity: Activity) {
    val registry = ActivityRegistry(activity)

    // The signature is checked by our server against Bazaar, not on the phone: no key in the app.
    private fun newPayment() = Payment(
        context = activity,
        config = PaymentConfiguration(localSecurityCheck = SecurityCheck.Disable),
    )

    // One per connection: a disconnect stops Poolakey's background thread for good, and a
    // Payment used again after it never answers a price or purchase query.
    private var payment = newPayment()
    private var connection: Connection? = null
    private var connected = false

    fun close() {
        connection?.disconnect()
        connection = null
        connected = false
    }

    fun onCall(call: MethodCall, result: MethodChannel.Result) {
        val reply = Once(result)
        when (call.method) {
            "connect" -> connect(reply)
            "skuDetails" -> {
                val raw = call.argument<Any>("skus")
                val skus = (raw as? List<*>)?.filterIsInstance<String>().orEmpty()
                    .filter { it in BillingBridge.knownSkus }.distinct()
                if (skus.isEmpty()) reply.error("failed") else skuDetails(skus, reply)
            }
            "purchase" -> {
                val sku = call.argument<Any>("sku") as? String
                val payload = call.argument<Any>("payload") as? String
                if (sku == null || payload == null ||
                    sku !in BillingBridge.knownSkus || !BillingBridge.validPayload(payload)
                ) {
                    reply.error("failed")
                } else {
                    purchase(sku, payload, reply)
                }
            }
            "ownedPurchases" -> ownedPurchases(reply)
            "disconnect" -> {
                close()
                reply.success(null)
            }
            else -> result.notImplemented()
        }
    }

    private fun connect(reply: Once) {
        if (connected) {
            reply.success(null)
            return
        }
        // A connection that is not up yet is still connecting: never open a second one.
        if (connection != null) {
            reply.error("failed")
            return
        }
        payment = newPayment()
        connection = payment.connect {
            connectionSucceed {
                connected = true
                reply.success(null)
            }
            connectionFailed { t ->
                connected = false
                connection = null
                // Bazaar missing or too old: nothing can be bought on this phone.
                val name = t.javaClass.simpleName
                reply.error(if (name.startsWith("BazaarNot")) "not_available" else "failed")
            }
            disconnected {
                connected = false
                connection = null
            }
        }
    }

    // Subscriptions are the media plans; the one-time product is the chat unlock.
    private fun isSubscription(sku: String) = sku.startsWith("media_")

    private fun skuDetails(skus: List<String>, reply: Once) {
        val inApp = skus.filterNot(::isSubscription)
        val subs = skus.filter(::isSubscription)
        val rows = mutableListOf<Map<String, String>>()
        fun subscriptions() {
            if (subs.isEmpty()) {
                reply.success(rows)
                return
            }
            payment.getSubscriptionSkuDetails(subs) {
                getSkuDetailsSucceed { list ->
                    list.forEach { rows += mapOf("sku" to it.sku, "price" to it.price, "title" to it.title) }
                    reply.success(rows)
                }
                getSkuDetailsFailed { reply.error("failed") }
            }
        }
        if (inApp.isEmpty()) {
            subscriptions()
            return
        }
        payment.getInAppSkuDetails(inApp) {
            getSkuDetailsSucceed { list ->
                list.forEach { rows += mapOf("sku" to it.sku, "price" to it.price, "title" to it.title) }
                subscriptions()
            }
            getSkuDetailsFailed { reply.error("failed") }
        }
    }

    private fun purchase(sku: String, payload: String, reply: Once) {
        val request = PurchaseRequest(productId = sku, payload = payload)
        val callback: ir.cafebazaar.poolakey.callback.PurchaseCallback.() -> Unit = {
            purchaseFlowBegan { }
            failedToBeginFlow { reply.error("failed") }
            purchaseCanceled { reply.error("cancelled") }
            purchaseFailed { reply.error("failed") }
            purchaseSucceed { info ->
                if (info.purchaseState == PurchaseState.PURCHASED) {
                    reply.success(row(info))
                } else {
                    reply.error("failed")
                }
            }
        }
        if (isSubscription(sku)) {
            payment.subscribeProduct(registry, request, callback)
        } else {
            payment.purchaseProduct(registry, request, callback)
        }
    }

    private fun ownedPurchases(reply: Once) {
        val rows = mutableListOf<Map<String, String>>()
        payment.getPurchasedProducts {
            querySucceed { list ->
                list.filter { it.purchaseState == PurchaseState.PURCHASED }.forEach { rows += row(it) }
                payment.getSubscribedProducts {
                    querySucceed { subs ->
                        subs.filter { it.purchaseState == PurchaseState.PURCHASED }.forEach { rows += row(it) }
                        reply.success(rows)
                    }
                    queryFailed { reply.error("failed") }
                }
            }
            queryFailed { reply.error("failed") }
        }
    }

    private fun row(info: PurchaseInfo) = mapOf("sku" to info.productId, "token" to info.purchaseToken)
}
