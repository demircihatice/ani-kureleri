import { useCallback, useEffect, useRef } from 'react';
import { AppState, Platform } from 'react-native';
import { useFocusEffect } from 'expo-router';
import type { DuyguFiltresi } from '../constants/duyguSunumu';
import { nativeSphere, subscribeSphereStatus } from '../services/edgeSphere';
import { galleryLight } from '../services/galleryLight';

export function useGalleryLight(filter: DuyguFiltresi) {
  const current = useRef(filter);
  const sync = useRef<(() => void) | undefined>(undefined);
  useEffect(() => {
    current.current = filter;
    sync.current?.();
  }, [filter]);
  useFocusEffect(useCallback(() => {
    if (Platform.OS !== 'android') return;
    const sphere = nativeSphere();
    if (!sphere) return;
    const session = galleryLight.open(async command => sphere.send(command));
    let active = AppState.currentState === 'active';
    let connected = false;
    const update = () => session.update(current.current, active, connected);
    sync.current = update;
    const app = AppState.addEventListener('change', state => {
      active = state === 'active';
      update();
    });
    const unsubscribe = subscribeSphereStatus(state => {
      connected = state === 'connected';
      update();
    });
    return () => {
      sync.current = undefined;
      app.remove();
      unsubscribe();
      session.close();
    };
  }, []));
}
