import type { ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text } from 'react-native';
import { RENKLER } from '../constants/tema';

interface DugmeOzellikleri {
  baslik: string;
  tiklaninca: () => void;
  bekliyor?: boolean;
  ikincil?: boolean;
  tehlikeli?: boolean;
  devreDisi?: boolean;
  kompakt?: boolean;
  simge?: ReactNode;
  koyuTehlike?: boolean;
}

export function Dugme({ baslik, tiklaninca, bekliyor = false, ikincil = false, tehlikeli = false,
  devreDisi = false, kompakt = false, simge, koyuTehlike = false }: DugmeOzellikleri) {
  const koyu = tehlikeli && koyuTehlike;
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={baslik}
      accessibilityState={{ disabled: bekliyor || devreDisi, busy: bekliyor }} disabled={bekliyor || devreDisi}
      onPress={tiklaninca}
      style={({ pressed }) => [stiller.dugme, ikincil && stiller.ikincil, tehlikeli && stiller.tehlikeli,
        koyu && stiller.koyuTehlike, !!simge && stiller.simgeli, kompakt && stiller.kompakt,
        (pressed || bekliyor || devreDisi) && { opacity: 0.65 }]}>
      {bekliyor ? <ActivityIndicator color={koyu ? '#FFB4B4' : ikincil || tehlikeli ? RENKLER.tehlike : '#FFFFFF'} />
        : <>{simge}<Text style={[stiller.yazi, ikincil && { color: RENKLER.yazi },
          tehlikeli && { color: RENKLER.tehlike }, koyu && { color: '#FFB4B4' }, kompakt && stiller.kompaktYazi]}>{baslik}</Text></>}
    </Pressable>
  );
}

const stiller = StyleSheet.create({
  dugme: { minHeight: 52, padding: 14, borderRadius: 18, backgroundColor: RENKLER.ana, alignItems: 'center', justifyContent: 'center' },
  kompakt: { minHeight: 42, paddingVertical: 9, paddingHorizontal: 14, borderRadius: 14 },
  ikincil: { backgroundColor: RENKLER.yumusak },
  tehlikeli: { backgroundColor: '#FFF5F5', borderWidth: 1, borderColor: RENKLER.tehlike },
  koyuTehlike: { backgroundColor: '#392324', borderColor: '#FFB4B4' },
  simgeli: { flexDirection: 'row', gap: 8 },
  yazi: { color: '#FFFFFF', fontSize: 16, fontWeight: '600' },
  kompaktYazi: { fontSize: 14 },
});
