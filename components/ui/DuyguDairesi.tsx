import { Pressable, StyleSheet, Text, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';
import { duyguSunumu, type DuyguKodu } from '../../constants/duyguSunumu';
import { RENKLER } from '../../constants/tema';
import { DuyguKarakteri } from './DuyguKarakteri';

export function DuyguDairesi({ kod, secili, onPress, boyut = 76 }: {
  kod: DuyguKodu;
  secili?: boolean;
  onPress: () => void;
  boyut?: number;
}) {
  const duygu = duyguSunumu(kod);
  if (!duygu) return null;
  const koyuCerceve = koyuRenk(duygu.zemin);
  const acikZemin = acikRenk(duygu.zemin);
  return <Pressable accessibilityRole="radio" accessibilityState={{ checked: !!secili }}
    accessibilityLabel={duygu.ad} onPress={onPress} style={s.kapsayici}>
    <View style={[s.daire, { width: boyut, height: boyut, borderRadius: boyut / 2, backgroundColor: acikZemin }, secili && { borderColor: koyuCerceve, borderWidth: 4 }]}>
      <DuyguKarakteri kod={kod} boyut={boyut * .56} />
      {secili && <View style={[s.onay, { backgroundColor: acikZemin }]}><Ionicons name="checkmark" size={14} color={koyuCerceve} /></View>}
    </View>
    <Text style={s.ad}>{duygu.ad}</Text>
  </Pressable>;
}

function koyuRenk(hex: string) {
  const temiz = hex.replace('#', '');
  if (!/^[0-9a-f]{6}$/i.test(temiz)) return RENKLER.anaKoyu;
  const rgb = [0, 2, 4].map(i => Math.max(0, Math.round(parseInt(temiz.slice(i, i + 2), 16) * .68)));
  return `#${rgb.map(v => v.toString(16).padStart(2, '0')).join('')}`;
}

function acikRenk(hex: string) {
  const temiz = hex.replace('#', '');
  if (!/^[0-9a-f]{6}$/i.test(temiz)) return '#F5F5F5';
  const rgb = [0, 2, 4].map(i => Math.round(parseInt(temiz.slice(i, i + 2), 16) * .2 + 255 * .8));
  return `#${rgb.map(v => v.toString(16).padStart(2, '0')).join('')}`;
}

const s = StyleSheet.create({
  kapsayici: { alignItems: 'center', gap: 6, minWidth: 86 },
  daire: { alignItems: 'center', justifyContent: 'center', borderWidth: 2, borderColor: 'transparent', position: 'relative' },
  ad: { color: RENKLER.yazi, fontSize: 13, fontWeight: '700', textAlign: 'center' },
  onay: { position: 'absolute', right: -3, bottom: -3, width: 23, height: 23, borderRadius: 12, alignItems: 'center', justifyContent: 'center', borderWidth: 2, borderColor: RENKLER.yuzey },
});
