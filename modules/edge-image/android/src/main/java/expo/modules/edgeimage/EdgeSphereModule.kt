package expo.modules.edgeimage

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.BluetoothLeScanner
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.os.Build
import android.os.Handler
import android.os.Looper
import expo.modules.kotlin.Promise
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.util.UUID

@SuppressLint("MissingPermission")
class EdgeSphereModule : Module() {
  private val serviceId = UUID.fromString("6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
  private val writeId = UUID.fromString("6E400002-B5A3-F393-E0A9-E50E24DCCA9E")
  private val batteryServiceId = UUID.fromString("0000180f-0000-1000-8000-00805f9b34fb")
  private val batteryLevelId = UUID.fromString("00002a19-0000-1000-8000-00805f9b34fb")
  private val clientConfigId = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
  private val emotions = setOf("anger", "shame", "joy", "disgust", "sadness", "surprise", "fear", "alexithymia")
  private val brightnessPattern = Regex("brightness:(?:[0-9]|[1-9][0-9]|100)")
  private val handler = Handler(Looper.getMainLooper())
  private var scanner: BluetoothLeScanner? = null
  private var scan: ScanCallback? = null
  private var connection: BluetoothGatt? = null
  private var characteristic: BluetoothGattCharacteristic? = null
  private var connecting: Promise? = null
  private data class Write(val command: String, val promise: Promise?)
  private val queue = ArrayDeque<Write>()
  private var pending: Write? = null
  private enum class BatteryOperation { READ, SUBSCRIBE }
  private var batteryCharacteristic: BluetoothGattCharacteristic? = null
  private var batteryLevel: Int? = null
  private var batteryOperation: BatteryOperation? = null
  private var batteryReadNeeded = false
  private var batterySubscribeNeeded = false
  private var batteryTimedOut = false
  private var writeRetries = 0

  private val connectionTimeout = Runnable { close("Küre bulunamadı veya bağlantı zaman aşımına uğradı.") }
  private val writeTimeout = Runnable { close("Küre yanıt vermedi.") }
  private val lightsOff = Runnable { enqueue("off", null) }
  private val retryWrite = Runnable { writeNext() }
  private val batteryTimeout = Runnable {
    batteryOperation = null
    batteryTimedOut = true
    writeNext()
  }

  private fun state() = when {
    characteristic != null -> "connected"
    connecting != null -> "connecting"
    else -> "idle"
  }

  private fun statusChanged() = sendEvent("onStatus", mapOf("state" to state()))

  private fun stopScan() {
    scan?.let { callback -> runCatching { scanner?.stopScan(callback) } }
    scanner = null
    scan = null
  }

  private fun close(message: String, notify: Boolean = true) {
    stopScan()
    handler.removeCallbacks(connectionTimeout)
    handler.removeCallbacks(writeTimeout)
    handler.removeCallbacks(lightsOff)
    handler.removeCallbacks(batteryTimeout)
    handler.removeCallbacks(retryWrite)
    connecting?.reject("SPHERE_CONNECTION", message, null)
    connecting = null
    pending?.promise?.reject("SPHERE_WRITE", message, null)
    pending = null
    while (queue.isNotEmpty()) queue.removeFirst().promise?.reject("SPHERE_WRITE", message, null)
    val oldConnection = connection
    connection = null
    characteristic = null
    batteryCharacteristic = null
    batteryOperation = null
    batteryReadNeeded = false
    batterySubscribeNeeded = false
    batteryTimedOut = false
    writeRetries = 0
    batteryLevel = null
    runCatching { oldConnection?.close() }
    if (notify) {
      statusChanged()
      sendEvent("onBattery", mapOf("level" to null))
    }
  }

  private val gattCallback = object : BluetoothGattCallback() {
    override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
      handler.post {
        if (connection !== gatt) return@post
        if (status != BluetoothGatt.GATT_SUCCESS || newState == BluetoothProfile.STATE_DISCONNECTED) {
          close("Küre bağlantısı kesildi.")
        } else if (newState == BluetoothProfile.STATE_CONNECTED &&
          !runCatching { gatt.discoverServices() }.getOrDefault(false)
        ) {
          close("Küre bağlantısı hazırlanamadı.")
        }
      }
    }

    override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
      handler.post {
        if (connection !== gatt) return@post
        val output = gatt.getService(serviceId)?.getCharacteristic(writeId)
        val writable = BluetoothGattCharacteristic.PROPERTY_WRITE or BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE
        if (status != BluetoothGatt.GATT_SUCCESS || output == null || (output.properties and writable) == 0) {
          close("Kürenin yazma kanalı bulunamadı.")
          return@post
        }
        handler.removeCallbacks(connectionTimeout)
        characteristic = output
        batteryCharacteristic = gatt.getService(batteryServiceId)?.getCharacteristic(batteryLevelId)
        val batteryProperties = batteryCharacteristic?.properties ?: 0
        batteryReadNeeded = (batteryProperties and BluetoothGattCharacteristic.PROPERTY_READ) != 0
        batterySubscribeNeeded = (batteryProperties and BluetoothGattCharacteristic.PROPERTY_NOTIFY) != 0
        connecting?.resolve()
        connecting = null
        statusChanged()
        writeNext()
      }
    }

    override fun onCharacteristicWrite(gatt: BluetoothGatt, output: BluetoothGattCharacteristic, status: Int) {
      handler.post {
        if (connection !== gatt || output.uuid != writeId) return@post
        val written = pending ?: return@post
        if (status != BluetoothGatt.GATT_SUCCESS) {
          close("Küre komutu gönderilemedi.")
          return@post
        }
        handler.removeCallbacks(writeTimeout)
        handler.removeCallbacks(lightsOff)
        pending = null
        if (written.command in emotions) handler.postDelayed(lightsOff, 10_000)
        written.promise?.resolve(true)
        writeNext()
      }
    }

    override fun onCharacteristicRead(gatt: BluetoothGatt, input: BluetoothGattCharacteristic, value: ByteArray, status: Int) {
      batteryRead(gatt, input, value, status)
    }

    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onCharacteristicRead(gatt: BluetoothGatt, input: BluetoothGattCharacteristic, status: Int) {
      batteryRead(gatt, input, input.value?.copyOf(), status)
    }

    override fun onCharacteristicChanged(gatt: BluetoothGatt, input: BluetoothGattCharacteristic, value: ByteArray) {
      batteryNotification(gatt, input, value)
    }

    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onCharacteristicChanged(gatt: BluetoothGatt, input: BluetoothGattCharacteristic) {
      batteryNotification(gatt, input, input.value?.copyOf())
    }

    override fun onDescriptorWrite(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
      handler.post {
        if (connection !== gatt || descriptor.uuid != clientConfigId ||
          !isBattery(descriptor.characteristic) || batteryOperation != BatteryOperation.SUBSCRIBE) return@post
        finishBatteryOperation()
      }
    }
  }

  private fun isBattery(input: BluetoothGattCharacteristic) =
    input.uuid == batteryLevelId && input.service?.uuid == batteryServiceId

  private fun publishBattery(value: ByteArray?) {
    val level = value?.singleOrNull()?.toInt()?.and(0xff) ?: return
    if (level > 100 || level == batteryLevel) return
    batteryLevel = level
    sendEvent("onBattery", mapOf("level" to level))
  }

  private fun batteryRead(gatt: BluetoothGatt, input: BluetoothGattCharacteristic, value: ByteArray?, status: Int) {
    handler.post {
      if (connection !== gatt || !isBattery(input) || batteryOperation != BatteryOperation.READ) return@post
      if (status == BluetoothGatt.GATT_SUCCESS) publishBattery(value)
      finishBatteryOperation()
    }
  }

  private fun batteryNotification(gatt: BluetoothGatt, input: BluetoothGattCharacteristic, value: ByteArray?) {
    handler.post {
      if (connection === gatt && isBattery(input) && characteristic != null) publishBattery(value)
    }
  }

  private fun finishBatteryOperation() {
    handler.removeCallbacks(batteryTimeout)
    batteryOperation = null
    writeNext()
  }

  @Suppress("DEPRECATION")
  private fun startBatteryOperation(gatt: BluetoothGatt) {
    val battery = batteryCharacteristic ?: return
    if (batteryReadNeeded) {
      batteryReadNeeded = false
      if (runCatching { gatt.readCharacteristic(battery) }.getOrDefault(false)) {
        batteryOperation = BatteryOperation.READ
        handler.postDelayed(batteryTimeout, 1_000)
        return
      }
    }
    if (!batterySubscribeNeeded) return
    batterySubscribeNeeded = false
    val descriptor = battery.getDescriptor(clientConfigId) ?: return
    val subscribed = runCatching {
      if (!gatt.setCharacteristicNotification(battery, true)) return@runCatching false
      val enable = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
      if (Build.VERSION.SDK_INT >= 33) gatt.writeDescriptor(descriptor, enable) == 0
      else {
        descriptor.value = enable
        gatt.writeDescriptor(descriptor)
      }
    }.getOrDefault(false)
    if (subscribed) {
      batteryOperation = BatteryOperation.SUBSCRIBE
      handler.postDelayed(batteryTimeout, 1_000)
    }
  }

  private fun startConnection(promise: Promise) {
    if (characteristic != null) {
      promise.resolve()
      return
    }
    if (connecting != null) {
      promise.reject("SPHERE_BUSY", "Küre aranıyor.", null)
      return
    }
    val context = appContext.reactContext ?: run {
      promise.reject("SPHERE_UNAVAILABLE", "Bluetooth başlatılamadı.", null)
      return
    }
    connecting = promise
    statusChanged()
    try {
      val adapter = context.getSystemService(BluetoothManager::class.java)?.adapter
      val leScanner = adapter?.bluetoothLeScanner ?: error("Bluetooth kapalı veya kullanılamıyor.")
      val callback = object : ScanCallback() {
        override fun onScanFailed(errorCode: Int) {
          handler.post { if (scan === this) close("Küre araması başlatılamadı.") }
        }

        override fun onScanResult(callbackType: Int, result: ScanResult) {
          handler.post {
            if (scan !== this) return@post
            try {
              val deviceName = result.scanRecord?.deviceName ?: result.device.name
              if (deviceName != "Ani Kureleri") return@post
              stopScan()
              connection = result.device.connectGatt(context, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
              if (connection == null) close("Küreye bağlanılamadı.")
            } catch (_: Exception) {
              close("Küreye bağlanılamadı.")
            }
          }
        }
      }
      scanner = leScanner
      scan = callback
      handler.postDelayed(connectionTimeout, 15_000)
      leScanner.startScan(callback)
    } catch (failure: Exception) {
      close(failure.message ?: "Bluetooth başlatılamadı.")
    }
  }

  private fun enqueue(command: String, promise: Promise?) {
    if (characteristic == null) {
      promise?.resolve(false)
      return
    }
    queue.addLast(Write(command, promise))
    writeNext()
  }

  @Suppress("DEPRECATION")
  private fun writeNext() {
    // Android shares one GATT operation slot between LED writes and battery setup.
    if (pending != null || batteryOperation != null) return
    val gatt = connection ?: return
    val output = characteristic ?: return
    if (queue.isEmpty()) {
      startBatteryOperation(gatt)
      return
    }
    handler.removeCallbacks(retryWrite)
    val write = queue.removeFirst()
    val bytes = write.command.toByteArray(Charsets.UTF_8)
    val mode = if ((output.properties and BluetoothGattCharacteristic.PROPERTY_WRITE) != 0)
      BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT else BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
    pending = write
    val started = runCatching {
      if (Build.VERSION.SDK_INT >= 33) {
        gatt.writeCharacteristic(output, bytes, mode) == 0
      } else {
        output.writeType = mode
        output.value = bytes
        gatt.writeCharacteristic(output)
      }
    }.getOrDefault(false)
    if (started) {
      batteryTimedOut = false
      writeRetries = 0
      handler.removeCallbacks(lightsOff)
      handler.postDelayed(writeTimeout, 4_000)
    } else if (batteryTimedOut) {
      // A late optional operation can temporarily keep the GATT client busy.
      pending = null
      if (writeRetries < 3) {
        writeRetries++
        queue.addFirst(write)
        handler.postDelayed(retryWrite, 150)
      } else {
        writeRetries = 0
        write.promise?.reject("SPHERE_WRITE", "Küre komutu gönderilemedi.", null)
        writeNext()
      }
    } else close("Küre komutu gönderilemedi.")
  }

  override fun definition() = ModuleDefinition {
    Name("EdgeSphere")
    Events("onStatus", "onBattery")
    AsyncFunction("status") { promise: Promise -> handler.post { promise.resolve(state()) }; Unit }
    AsyncFunction("batteryLevel") { promise: Promise ->
      handler.post { promise.resolve(batteryLevel as Any?) }
      Unit
    }
    AsyncFunction("connect") { promise: Promise -> handler.post { startConnection(promise) }; Unit }
    AsyncFunction("disconnect") { promise: Promise -> handler.post { close("Küre bağlantısı kullanıcı tarafından kesildi."); promise.resolve() }; Unit }
    AsyncFunction("send") { command: String, promise: Promise ->
      handler.post {
        if (command in emotions || command == "analyzing" || command == "off" || brightnessPattern.matches(command)) enqueue(command, promise)
        else promise.reject("SPHERE_COMMAND", "Geçersiz küre komutu.", null)
      }
      Unit
    }
    OnDestroy { handler.post { close("Küre oturumu kapandı.", notify = false) } }
  }
}
