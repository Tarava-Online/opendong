package io.github.opendong.dongino

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews

/**
 * The home screen widget: one button per category and «+», each opening the quick expense form
 * in the app. It shows the same to everyone and knows nothing about the user or the session.
 */
class QuickExpenseWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val views = RemoteViews(context.packageName, R.layout.widget_quick_expense)
        BUTTONS.forEachIndexed { index, (view, category) ->
            views.setOnClickPendingIntent(view, open(context, index, category))
        }
        manager.updateAppWidget(ids, views)
    }

    private fun open(context: Context, requestCode: Int, category: String): PendingIntent {
        val intent = Intent(context, MainActivity::class.java)
            .setAction(HomeWidgetBridge.ACTION_QUICK_EXPENSE)
            .putExtra(HomeWidgetBridge.EXTRA_CATEGORY, category)
            // The running app gets the tap in onNewIntent, also under a photo picker.
            .addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or
                    Intent.FLAG_ACTIVITY_CLEAR_TOP or
                    Intent.FLAG_ACTIVITY_SINGLE_TOP,
            )
        // Extras do not tell pending intents apart: the request code does.
        return PendingIntent.getActivity(
            context,
            requestCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private companion object {
        /** The category names of the contract; an empty one for «+». */
        val BUTTONS = listOf(
            R.id.widget_add to "",
            R.id.widget_food to "food",
            R.id.widget_groceries to "groceries",
            R.id.widget_transport to "transport",
            R.id.widget_fuel to "fuel",
        )
    }
}
