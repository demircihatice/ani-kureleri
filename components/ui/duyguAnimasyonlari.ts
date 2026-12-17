import type { DuyguKodu } from '../../constants/duyguSunumu';

export type DuyguAnimasyonAnahtari = 'salla' | 'cekingen' | 'zipla' | 'geriCekil' | 'uzul' | 'saskin' | 'titret' | 'nefes';

// Karakter görselleri aynı kalır; yalnızca giriş hareketinin profili değişir.
export const DUYGU_ANIMASYONLARI: Record<DuyguKodu, DuyguAnimasyonAnahtari> = {
  anger: 'salla', shame: 'cekingen', joy: 'zipla', disgust: 'geriCekil',
  sadness: 'uzul', surprise: 'saskin', fear: 'titret', alexithymia: 'nefes',
};

export type DuyguBasariYerlesimi = {
  karakterBoyut: number;
  karakterTop: number;
};

// PNG'lerin baş/kol boşlukları ve hareket alanları dikkate alınarak karakter boyutu ve düşey konumu ayrı ayrı ayarlanır.
export const DUYGU_BASARI_YERLESIMLERI: Record<DuyguKodu, DuyguBasariYerlesimi> = {
  anger: { karakterBoyut: 218, karakterTop: 44 },
  shame: { karakterBoyut: 210, karakterTop: 50 },
  joy: { karakterBoyut: 224, karakterTop: 38 },
  disgust: { karakterBoyut: 220, karakterTop: 46 },
  sadness: { karakterBoyut: 214, karakterTop: 52 },
  surprise: { karakterBoyut: 224, karakterTop: 38 },
  fear: { karakterBoyut: 226, karakterTop: 36 },
  alexithymia: { karakterBoyut: 214, karakterTop: 52 },
};
