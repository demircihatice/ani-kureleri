import { Image, type ImageSourcePropType, StyleSheet, View } from 'react-native';
import { duyguSunumu, type DuyguKodu } from '../../constants/duyguSunumu';

// React Native/Metro statik asset eşleştirmesi: dinamik require kullanılmaz.
const DUYGU_GORSELLERI: Record<DuyguKodu, ImageSourcePropType> = {
  anger: require('../../assets/emotions/anger.png'),
  shame: require('../../assets/emotions/shame.png'),
  joy: require('../../assets/emotions/joy.png'),
  disgust: require('../../assets/emotions/disgust.png'),
  sadness: require('../../assets/emotions/sadness.png'),
  surprise: require('../../assets/emotions/surprise.png'),
  fear: require('../../assets/emotions/fear.png'),
  alexithymia: require('../../assets/emotions/alexithymia.png'),
};

/** Kullanıcının hazırladığı şeffaf 3D duygu karakterini gösterir. */
export function DuyguKarakteri({ kod, boyut = 62 }: { kod: DuyguKodu; boyut?: number }) {
  const duygu = duyguSunumu(kod);
  if (!duygu) return null;
  return <View accessible accessibilityRole="image" accessibilityLabel={`${duygu.ad} karakteri`}
    style={[s.karakter, { width: boyut, height: boyut }]}>
    <Image source={DUYGU_GORSELLERI[kod]} resizeMode="contain"
      accessibilityLabel={`${duygu.ad} 3D karakteri`} style={s.gorsel} />
  </View>;
}

const s = StyleSheet.create({
  karakter: { alignItems: 'center', justifyContent: 'center', overflow: 'visible' },
  gorsel: { width: '100%', height: '100%' },
});
