package aero.flyfun.forms.ui.settings

import android.content.res.Resources
import aero.flyfun.forms.R
import aero.flyfun.forms.data.DataTransfer
import aero.flyfun.forms.data.FormFiles
import aero.flyfun.forms.data.LocalDataEraser
import aero.flyfun.forms.logic.DataFileCrypto
import aero.flyfun.forms.logic.InterchangeMerge
import aero.flyfun.forms.logic.MergeSummary
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import java.io.File

sealed interface TransferState {
    data object Idle : TransferState
    data object Working : TransferState

    /** Export finished; the passphrase is shown as a reminder and never stored. */
    data class Exported(val file: File, val passphrase: String?) : TransferState

    /** Decoded but nothing written yet - the user confirms from here. */
    data class Previewed(val summary: MergeSummary) : TransferState
    data class Imported(val summary: MergeSummary) : TransferState
    data class NeedsPassword(val bytes: ByteArray) : TransferState {
        override fun equals(other: Any?) = this === other
        override fun hashCode() = System.identityHashCode(this)
    }
    data class Failed(val message: String) : TransferState

    /** "Delete all data" finished. The account is untouched. */
    data object Erased : TransferState
}

class DataTransferViewModel(
    private val transfer: DataTransfer,
    private val eraser: LocalDataEraser,
    private val cacheDir: File,
    private val appVersion: String,
    /** The app's (not an activity's) resources, for messages this shows; see strings.xml. */
    private val resources: Resources,
) : ViewModel() {

    private val _state = MutableStateFlow<TransferState>(TransferState.Idle)
    val state = _state.asStateFlow()

    private var pending: MergeSummary? = null

    /** Pre-filled in the export dialog; the user may keep it or type their own. */
    fun suggestPassphrase(): String = DataFileCrypto.generatePassphrase()

    fun exportEncrypted(passphrase: String) = viewModelScope.launch {
        _state.value = TransferState.Working
        _state.value = runCatching {
            val bytes = transfer.exportEncrypted(appVersion, DataFileCrypto.normalisePassphrase(passphrase))
            val file = outDir().resolve("flyfun-forms-data.ffdata")
            file.writeBytes(bytes)
            TransferState.Exported(file, passphrase.trim())
        }.getOrElse { TransferState.Failed(it.message ?: resources.getString(R.string.settings_export_failed)) }
    }

    /** GDPR Art. 20: machine-readable, and deliberately not encrypted. */
    fun exportPlain() = viewModelScope.launch {
        _state.value = TransferState.Working
        _state.value = runCatching {
            val file = outDir().resolve("flyfun-forms-export.json")
            file.writeText(transfer.exportPlain(appVersion))
            TransferState.Exported(file, null)
        }.getOrElse { TransferState.Failed(it.message ?: resources.getString(R.string.settings_export_failed)) }
    }

    fun previewImport(bytes: ByteArray, password: String? = null) = viewModelScope.launch {
        _state.value = TransferState.Working
        if (DataFileCrypto.looksEncrypted(bytes) && password == null) {
            _state.value = TransferState.NeedsPassword(bytes)
            return@launch
        }
        _state.value = runCatching {
            val (_, summary) = transfer.preview(bytes, password?.let(DataFileCrypto::normalisePassphrase))
            pending = summary
            TransferState.Previewed(summary)
        }.getOrElse {
            when (it) {
                is DataFileCrypto.WrongPasswordException ->
                    TransferState.Failed(resources.getString(R.string.settings_wrong_password))
                else -> TransferState.Failed(it.message ?: resources.getString(R.string.settings_could_not_read_file))
            }
        }
    }

    fun confirmImport() = viewModelScope.launch {
        val summary = pending ?: return@launch
        _state.value = TransferState.Working
        _state.value = runCatching {
            transfer.apply(summary)
            pending = null
            TransferState.Imported(summary)
        }.getOrElse { TransferState.Failed(it.message ?: resources.getString(R.string.settings_import_failed)) }
    }

    /** GDPR Art. 17 on the device: every person, document, aircraft, flight and trip. */
    fun eraseAll() = viewModelScope.launch {
        pending = null
        _state.value = TransferState.Working
        _state.value = runCatching {
            eraser.eraseAll()
            TransferState.Erased
        }.getOrElse { TransferState.Failed(it.message ?: resources.getString(R.string.settings_delete_all_data_failed)) }
    }

    /** Something went wrong before the view model had anything to do: a file that could not be read. */
    fun fail(message: String) {
        pending = null
        _state.value = TransferState.Failed(message)
    }

    fun reset() {
        // The export dialog closing is the pilot saying they are done with
        // the file: it goes now, not at the next sweep (audit D12).
        (_state.value as? TransferState.Exported)?.let { discard(it.file) }
        pending = null
        _state.value = TransferState.Idle
    }

    /** Saved elsewhere: the plaintext export's copy here is no longer needed. */
    fun saved(file: File) {
        if (FormFiles.isPlaintextExport(file)) discard(file)
    }

    /** Back from a share: the plaintext export goes once the target has had a moment to read it. */
    fun shared(file: File) {
        if (!FormFiles.isPlaintextExport(file)) return
        viewModelScope.launch {
            delay(FormFiles.PLAINTEXT_SHARE_GRACE.toMillis())
            discard(file)
        }
    }

    private fun discard(file: File) {
        viewModelScope.launch(Dispatchers.IO) { file.delete() }
    }

    // Same directory as generated forms, so the same purge clears exports.
    private fun outDir() = FormFiles.dir(cacheDir)

    /** Kept so the import sheet can describe what it is about to do. */
    val mergeDescription: String? get() = pending?.describe()

    @Suppress("unused")
    private val encoder = InterchangeMerge
}
