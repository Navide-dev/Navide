package dev.navide.mobile.push

import android.app.Activity
import android.os.Bundle

/**
 * Screenshots only (debug builds): posts the notification a push would, without FCM.
 * Every string extra becomes one entry of the push data, e.g.
 * `adb shell am start -n dev.navide.mobile/.push.DebugPushActivity --es kind awaiting --es paneName lead`.
 */
class DebugPushActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val extras = intent.extras
        val data = extras?.keySet().orEmpty().mapNotNull { key -> extras?.getString(key)?.let { key to it } }.toMap()
        showPushNotification(this, data)
        finish()
    }
}
