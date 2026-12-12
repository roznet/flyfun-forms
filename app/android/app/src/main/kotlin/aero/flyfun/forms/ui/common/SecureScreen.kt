package aero.flyfun.forms.ui.common

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.view.Window
import android.view.WindowManager
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.ui.platform.LocalView
import java.util.WeakHashMap

/**
 * Keeps this screen out of screenshots, screen recordings and casting while it
 * is shown (FLAG_SECURE): passport details, the scanner's camera view, a
 * passphrase. Per screen rather than app-wide so a flight or a form can still
 * be screenshotted (audit N15).
 *
 * Counted per window: going from one secure screen to another composes the
 * new one before the old one is disposed, and two panes of a list-detail
 * layout can both be secure. Dialogs and sheets have their own window; they
 * inherit the flag when opened over a secure screen, and passphrase dialogs
 * set `SecureFlagPolicy.SecureOn` themselves.
 */
@Composable
fun SecureScreen() {
    val view = LocalView.current
    DisposableEffect(view) {
        val window = view.context.findActivity()?.window
        if (window != null) SecureWindows.acquire(window)
        onDispose { if (window != null) SecureWindows.release(window) }
    }
}

private object SecureWindows {
    private val holders = WeakHashMap<Window, Int>()

    fun acquire(window: Window) {
        val count = holders[window] ?: 0
        if (count == 0) window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        holders[window] = count + 1
    }

    fun release(window: Window) {
        val count = (holders[window] ?: 1) - 1
        if (count <= 0) {
            holders.remove(window)
            window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        } else {
            holders[window] = count
        }
    }
}

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}
