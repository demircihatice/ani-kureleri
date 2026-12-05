import { requireOptionalNativeModule } from 'expo';
import { PermissionsAndroid, Platform } from 'react-native';
import type { DuyguKodu } from '../constants/duyguSunumu';

export type SphereCommand = DuyguKodu | 'analyzing' | 'off' | `brightness:${number}`;
export type SphereStatus = 'idle' | 'connecting' | 'connected';
type SphereModule = {
  connect(): Promise<void>;
  disconnect?(): Promise<void>;
  status(): Promise<SphereStatus>;
  batteryLevel?(): Promise<number | null>;
  send(command: SphereCommand): Promise<boolean>;
  addListener(event: 'onStatus', listener: (event: { state: SphereStatus }) => void): { remove(): void };
  addListener(event: 'onBattery', listener: (event: { level: number | null }) => void): { remove(): void };
};

export function brightnessCommand(level: number): SphereCommand {
  const safe = Math.max(0, Math.min(100, Math.round(level)));
  return `brightness:${safe}`;
}

export async function disconnectSphere(sphere: SphereModule) {
  if (!sphere.disconnect) throw new Error('Bu cihazdaki BLE modülü bağlantıyı kesmeyi desteklemiyor.');
  await sphere.disconnect();
}

export function nativeSphere() {
  return Platform.OS === 'android' ? requireOptionalNativeModule<SphereModule>('EdgeSphere') : null;
}

export function observeSphereBattery(onLevel: (level: number | null) => void) {
  const sphere = nativeSphere();
  if (!sphere?.batteryLevel) return;
  let active = true;
  let eventReceived = false;
  const publish = (level: number | null) => {
    onLevel(typeof level === 'number' && Number.isInteger(level) && level >= 0 && level <= 100 ? level : null);
  };
  const subscription = sphere.addListener('onBattery', ({ level }) => {
    eventReceived = true;
    if (active) publish(level);
  });
  void sphere.batteryLevel().then(level => {
    if (active && !eventReceived) publish(level);
  }).catch(() => {});
  return () => {
    active = false;
    subscription.remove();
  };
}

export async function connectSphere(sphere: SphereModule) {
  const { PERMISSIONS, RESULTS } = PermissionsAndroid;
  const permissions = Number(Platform.Version) >= 31
    ? [PERMISSIONS.BLUETOOTH_SCAN, PERMISSIONS.BLUETOOTH_CONNECT]
    : [PERMISSIONS.ACCESS_FINE_LOCATION];
  const results = await PermissionsAndroid.requestMultiple(permissions);
  if (permissions.some(permission => results[permission] !== RESULTS.GRANTED)) {
    throw new Error('Küreye bağlanmak için gereken izin verilmedi.');
  }
  await sphere.connect();
}
