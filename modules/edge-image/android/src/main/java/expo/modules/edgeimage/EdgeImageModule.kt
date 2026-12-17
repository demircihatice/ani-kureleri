package expo.modules.edgeimage

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.OpenableColumns
import androidx.exifinterface.media.ExifInterface
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.io.File
import java.io.InputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest

class EdgeImageModule : Module() {
  private val context get() = requireNotNull(appContext.reactContext)

  private fun uri(value: String): Uri = Uri.parse(value).also {
    require(it.scheme == "file" || it.scheme == "content") { "Yalnız yerel dosyalar kullanılabilir." }
  }

  private fun input(value: Uri): InputStream =
    requireNotNull(context.contentResolver.openInputStream(value)) { "Dosya okunamadı." }

  private fun privateFile(value: String): File {
    val local = uri(value)
    require(local.scheme == "file")
    val file = File(requireNotNull(local.path)).canonicalFile
    require(file.parentFile?.canonicalPath == File(context.filesDir, "edge-models-a32-2").canonicalPath)
    return file
  }

  private fun digest(stream: InputStream): String {
    val hash = MessageDigest.getInstance("SHA-256")
    val buffer = ByteArray(65536)
    while (true) {
      val count = stream.read(buffer)
      if (count < 0) break
      hash.update(buffer, 0, count)
    }
    return hash.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
  }

  private fun verified(file: File, size: Int, expected: String): Boolean =
    file.isFile && file.length() == size.toLong() && file.inputStream().use(::digest) == expected

  private fun copyVerified(target: File, size: Int, expected: String, open: () -> InputStream) {
    val temporary = File.createTempFile("edge-", ".tmp", target.parentFile)
    try {
      open().use { stream ->
        temporary.outputStream().use { out ->
          val buffer = ByteArray(65536)
          var total = 0
          while (true) {
            val count = stream.read(buffer)
            if (count < 0) break
            total += count
            require(total <= size) { "Model boyutu değişmiş: ${target.name}" }
            out.write(buffer, 0, count)
          }
          require(total == size)
        }
      }
      require(verified(temporary, size, expected)) { "Model SHA-256 değeri uyuşmuyor: ${target.name}" }
      target.delete()
      require(temporary.renameTo(target)) { "Model kaydedilemedi: ${target.name}" }
    } finally {
      temporary.delete()
    }
  }

  private fun rgb(value: String): ByteArray {
    val source = uri(value)
    val limit = 10L * 1024 * 1024
    context.contentResolver.openAssetFileDescriptor(source, "r")?.use {
      require(it.length <= limit) { "Fotoğraf en fazla 10 MiB olabilir." }
    }
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    input(source).use { BitmapFactory.decodeStream(it, null, bounds) }
    val w = bounds.outWidth
    val h = bounds.outHeight
    require(w in 1..16384 && h in 1..16384 && w.toLong() * h <= 20_000_000) {
      "Fotoğraf boyutu desteklenmiyor (en fazla 20 MP)."
    }
    val orientation = input(source).use {
      ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)
    }
    val rotated = orientation in 5..8
    val width = if (rotated) h else w
    val height = if (rotated) w else h
    val result = ByteArray(8 + width * height * 3)
    ByteBuffer.wrap(result).order(ByteOrder.LITTLE_ENDIAN).putInt(width).putInt(height)
    val options = BitmapFactory.Options().apply {
      inPreferredConfig = Bitmap.Config.ARGB_8888
      inPremultiplied = false
      inScaled = false
    }
    val bitmap = input(source).use { BitmapFactory.decodeStream(it, null, options) }
      ?: error("Fotoğraf çözülemedi.")
    try {
      require(bitmap.width == w && bitmap.height == h)
      val scan = IntArray(w)
      for (y in 0 until h) {
        bitmap.getPixels(scan, 0, w, 0, y, w, 1)
        for (x in 0 until w) {
          val position = when (orientation) {
            2 -> y * width + w - 1 - x
            3 -> (h - 1 - y) * width + w - 1 - x
            4 -> (h - 1 - y) * width + x
            5 -> x * width + y
            6 -> x * width + h - 1 - y
            7 -> (w - 1 - x) * width + h - 1 - y
            8 -> (w - 1 - x) * width + y
            else -> y * width + x
          }
          val offset = 8 + 3 * position
          val argb = scan[x]
          result[offset] = (argb shr 16).toByte()
          result[offset + 1] = (argb shr 8).toByte()
          result[offset + 2] = argb.toByte()
        }
      }
    } finally {
      bitmap.recycle()
    }
    return result
  }

  override fun definition() = ModuleDefinition {
    Name("EdgeImage")
    AsyncFunction("decodeRgb") { value: String -> rgb(value) }
    AsyncFunction("modelSourceName") { value: String ->
      val source = uri(value)
      if (source.scheme == "file") source.lastPathSegment else {
        context.contentResolver.query(source, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
          if (it.moveToFirst()) it.getString(0) else null
        }
      }
    }
    AsyncFunction("verifiedModelPath") { value: String, size: Int, expected: String ->
      val file = privateFile(value)
      require(verified(file, size, expected)) {
        "Model eksik veya SHA-256 değeri uyuşmuyor: ${file.name}"
      }
      file.absolutePath
    }
    AsyncFunction("verifiedBundledFacePath") { value: String, size: Int, expected: String ->
      val target = privateFile(value)
      require(target.name == "emotieff_b0_encoder.onnx" || target.name == "emotieff_seed42_head.onnx")
      if (!verified(target, size, expected)) {
        copyVerified(target, size, expected) { context.assets.open("edge-emotieff/${target.name}") }
      }
      target.absolutePath
    }
    AsyncFunction("installBundledModel") { name: String, size: Int, expected: String ->
      require(name.matches(Regex("[A-Za-z0-9_.-]+"))) { "Geçersiz model adı." }
      val target = File(context.filesDir, "edge-models-a32-2/$name").canonicalFile
      require(target.parentFile?.canonicalPath == File(context.filesDir, "edge-models-a32-2").canonicalPath)
      target.parentFile?.mkdirs()
      if (!verified(target, size, expected)) {
        val asset = if (name == "emotieff_b0_encoder.onnx" || name == "emotieff_seed42_head.onnx") {
          "edge-emotieff/$name"
        } else {
          name
        }
        copyVerified(target, size, expected) { context.assets.open(asset) }
      }
      target.absolutePath
    }
    AsyncFunction("installModel") { source: String, destination: String, size: Int, expected: String ->
      val target = privateFile(destination)
      copyVerified(target, size, expected) { input(uri(source)) }
    }
  }
}
