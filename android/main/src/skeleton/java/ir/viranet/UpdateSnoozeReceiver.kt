package ir.viranet

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Explicit, in-app receiver for the update notification's «بعداً» action. Not exported. */
class UpdateSnoozeReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent?) {
        if (i?.action != Updater.ACTION_LATER) return
        Updater.snooze(c, i.getLongExtra(Updater.EXTRA_CODE, 0))
    }
}
