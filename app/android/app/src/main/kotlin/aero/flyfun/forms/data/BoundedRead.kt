package aero.flyfun.forms.data

import android.content.ContentResolver
import android.net.Uri
import android.provider.OpenableColumns
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream

/**
 * Reading a file the pilot picked to import (a data file, a people CSV) into
 * memory, with a ceiling (audit N19). A real export is a few hundred KB; a
 * picked video or a provider that streams forever would otherwise run the app
 * out of memory.
 */
object ImportRead {
    const val MAX_BYTES: Long = 50L * 1024 * 1024
}

class FileTooLargeException : IOException("File is larger than ${ImportRead.MAX_BYTES} bytes")

/** Everything in the stream, or [FileTooLargeException] once it passes [maxBytes]. */
fun InputStream.readAtMost(maxBytes: Long = ImportRead.MAX_BYTES): ByteArray {
    val out = ByteArrayOutputStream()
    val buffer = ByteArray(64 * 1024)
    var total = 0L
    while (true) {
        val n = read(buffer)
        if (n < 0) break
        total += n
        if (total > maxBytes) throw FileTooLargeException()
        out.write(buffer, 0, n)
    }
    return out.toByteArray()
}

/**
 * The picked file's bytes. Refuses up front when the provider reports a size
 * over the limit, and stops reading there when it reports none. Blocking: call
 * off the main thread.
 */
fun ContentResolver.readImport(uri: Uri, maxBytes: Long = ImportRead.MAX_BYTES): ByteArray {
    val reported = runCatching {
        query(uri, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst() && !cursor.isNull(0)) cursor.getLong(0) else null
        }
    }.getOrNull()
    if (reported != null && reported > maxBytes) throw FileTooLargeException()
    return openInputStream(uri)?.use { it.readAtMost(maxBytes) } ?: throw IOException("Could not open $uri")
}
