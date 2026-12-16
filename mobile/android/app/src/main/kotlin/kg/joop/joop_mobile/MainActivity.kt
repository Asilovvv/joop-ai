package kg.joop.joop_mobile

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    // lib/core/browser.dart: an https address in the phone's browser (the panel's billing page, a WhatsApp chat with a
    // customer), and a customer's number in the phone's dialer. The dialer only shows the number: the owner presses
    // call, so the app needs no permission to place calls.
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "kg.joop/browser").setMethodCallHandler { call, result ->
            val arg = call.arguments as? String
            val intent = when {
                arg == null -> null
                call.method == "open" && arg.startsWith("https://") -> Intent(Intent.ACTION_VIEW, Uri.parse(arg))
                call.method == "dial" && DIALABLE.matches(arg) -> Intent(Intent.ACTION_DIAL, Uri.parse("tel:$arg"))
                else -> null
            }
            if (intent == null) {
                result.success(false)
                return@setMethodCallHandler
            }
            try {
                startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                result.success(true)
            } catch (e: ActivityNotFoundException) {
                result.success(false)
            }
        }
    }

    companion object {
        private val DIALABLE = Regex("^\\+?[0-9]{5,15}$")
    }
}
