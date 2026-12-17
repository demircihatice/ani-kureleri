import { ScrollView, Text, View, useWindowDimensions } from 'react-native';
import { ORTAK } from '../constants/tema';
import { Dugme } from './Dugme';
import { DuyguKarakteri } from './ui/DuyguKarakteri';

const karakterler = [
  { kod: 'anger', bosluk: 0 },
  { kod: 'fear', bosluk: 8 },
  { kod: 'shame', bosluk: 14 },
  { kod: 'sadness', bosluk: 17 },
  { kod: 'joy', bosluk: 17 },
  { kod: 'surprise', bosluk: 14 },
  { kod: 'disgust', bosluk: 8 },
  { kod: 'alexithymia', bosluk: 0 },
] as const;
const karakterAraligi = 3;

export function HesapSilmeOnayi({ sonAdim, bekliyor, hesapSilindi, hata, koyu, devam, kapat }: {
  sonAdim: boolean;
  bekliyor: boolean;
  hesapSilindi: boolean;
  hata: string | null;
  koyu: boolean;
  devam: () => void;
  kapat: () => void;
}) {
  const { width } = useWindowDimensions();
  // Match the preview's 396 dp panel, 20 dp outer margins and inner padding.
  const icerikGenisligi = Math.min(396, width - 40) - 40;
  const boyut = Math.max(0, Math.min(46,
    (icerikGenisligi - (karakterler.length - 1) * karakterAraligi) / karakterler.length));
  return <ScrollView style={{ flexShrink: 1 }} contentContainerStyle={{ gap: 14 }}>
    {!sonAdim && <View importantForAccessibility="no-hide-descendants" accessibilityElementsHidden
      style={{ flexDirection: 'row', justifyContent: 'center', gap: karakterAraligi, paddingVertical: 6 }}>
      {karakterler.map(({ kod, bosluk }) => <View key={kod} style={{ marginTop: bosluk }}>
        <DuyguKarakteri kod={kod} boyut={boyut} />
      </View>)}
    </View>}
    <Text accessibilityRole="header" style={[ORTAK.baslik, { fontSize: 22, textAlign: 'center' }, koyu && { color: '#FFFFFF' }]}>
      {hesapSilindi ? 'Hesabın silindi' : sonAdim ? 'Hesap silmeyi onayla' : 'Hesabına veda etmek istediğine emin misin?'}
    </Text>
    <Text style={[ORTAK.metin, { textAlign: 'center' }, koyu && { color: '#C8C8C8' }]}>
      {hesapSilindi ? 'Bu cihazdaki temizliği ve çıkış işlemini tamamlayabilirsin.'
        : sonAdim ? 'Bu işlem geri alınamaz. Hesabınızı ve hesabınıza bağlı anılarınızı kalıcı olarak silmek üzeresiniz.'
          : 'Hesabın ve hesabına bağlı anıların kalıcı olarak silinecek. Bu işlem geri alınamaz.'}
    </Text>
    {hata && <Text accessibilityRole="alert" accessibilityLiveRegion="assertive" style={[ORTAK.hata, koyu && { color: '#FFB4B4' }]}>{hata}</Text>}
    <Dugme baslik={hesapSilindi ? 'Temizliği tamamla' : sonAdim ? 'Silmeyi onayla' : 'Evet, hesabımı sil'}
      tehlikeli={!hesapSilindi} bekliyor={bekliyor} tiklaninca={devam} />
    {!hesapSilindi && <Dugme baslik={sonAdim ? 'İptal' : 'Vazgeç'} ikincil devreDisi={bekliyor} tiklaninca={kapat} />}
  </ScrollView>;
}
