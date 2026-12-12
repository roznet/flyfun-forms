package aero.flyfun.forms.data

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.InputStream

class BoundedReadTest {

    @Test
    fun `a stream within the limit is read whole`() {
        val bytes = ByteArray(200_000) { it.toByte() }
        assertArrayEquals(bytes, ByteArrayInputStream(bytes).readAtMost(200_000))
    }

    @Test
    fun `a stream past the limit fails rather than filling memory`() {
        assertThrows(FileTooLargeException::class.java) {
            ByteArrayInputStream(ByteArray(1001)).readAtMost(1000)
        }
    }

    @Test
    fun `an endless stream stops at the limit`() {
        val endless = object : InputStream() {
            override fun read(): Int = 0
            override fun read(b: ByteArray, off: Int, len: Int): Int = len
        }
        assertThrows(FileTooLargeException::class.java) { endless.readAtMost(1_000_000) }
    }
}
