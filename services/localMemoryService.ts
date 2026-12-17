import type { DuyguFiltresi, DuyguKodu } from '../constants/duyguSunumu';
import { aniDuzenlemesiniDogrula, yerelTarih } from '../lib/aniDogrulama';
import type { AniDuzenleme, AniDetayi, SecilenFotograf } from '../types/ani';
import type { GaleriAnisi } from '../types/galeri';

const prefix = 'anikureleri:yerel-ani:';
type Kayit = {
  id: string; baslik: string; aciklama: string | null; tarih: string;
  duygu: DuyguKodu; olusturuldu: number;
};

export const yerelAniId = (id: string) => /^yerel-[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id);

function hesapAnahtari(kullaniciId: string) {
  if (!/^[\w-]+$/.test(kullaniciId)) throw new Error('Kayıt için hesabına giriş yap.');
  return `${prefix}${kullaniciId}:`;
}

async function depo() {
  return (await import('@react-native-async-storage/async-storage')).default;
}

async function fotografDosyasi(kullaniciId: string, id: string) {
  hesapAnahtari(kullaniciId);
  if (!yerelAniId(id)) throw new Error('Anı kimliği geçersiz.');
  const { Directory, File, Paths } = await import('expo-file-system');
  const dizin = new Directory(Paths.document, 'yerel-anilar', kullaniciId);
  return { dizin, dosya: new File(dizin, `${id}.jpg`) };
}

function fotografYolu(kullaniciId: string, id: string) {
  return `${kullaniciId}/${id}/0.jpg`;
}

export async function yerelAniKaydet(kullaniciId: string, analizId: string, fotograf: SecilenFotograf, duygu: DuyguKodu) {
  const id = `yerel-${analizId}`;
  const anahtar = hesapAnahtari(kullaniciId) + id;
  const { dizin, dosya } = await fotografDosyasi(kullaniciId, id);
  const saklama = await depo();
  if (dosya.exists && await saklama.getItem(anahtar)) return;
  const { fotografiHazirla } = await import('./photoService');
  const jpeg = await fotografiHazirla(fotograf);
  const zaman = new Date();
  const kayit: Kayit = { id, baslik: 'Yeni Anı', aciklama: null, tarih: yerelTarih(zaman), duygu, olusturuldu: zaman.getTime() };
  dizin.create({ idempotent: true, intermediates: true });
  dosya.create({ overwrite: true });
  dosya.write(new Uint8Array(jpeg));
  // The photo is readable before it becomes visible in the gallery.
  await saklama.setItem(anahtar, JSON.stringify(kayit));
}

export async function yerelGaleri(kullaniciId: string, filtre: DuyguFiltresi, ay: string, son: string) {
  const onEk = hesapAnahtari(kullaniciId);
  const saklama = await depo();
  const anahtarlar = (await saklama.getAllKeys()).filter(key => key.startsWith(onEk) && yerelAniId(key.slice(onEk.length)));
  const kayitlar = await Promise.all(anahtarlar.map(async key => {
    const raw = await saklama.getItem(key);
    return raw ? JSON.parse(raw) as Kayit : null;
  }));
  const mevcut = kayitlar.filter((kayit): kayit is Kayit => kayit !== null);
  const anilar: GaleriAnisi[] = await Promise.all(mevcut
    .filter(kayit => filtre === 'tumu' || kayit.duygu === filtre)
    .sort((a, b) => b.tarih.localeCompare(a.tarih) || b.olusturuldu - a.olusturuldu)
    .map(async kayit => {
      const { dosya } = await fotografDosyasi(kullaniciId, kayit.id);
      return { id: kayit.id, baslik: kayit.baslik, tarih: kayit.tarih, duygu: kayit.duygu,
        kapak: dosya.exists ? dosya.uri : null, fotografYolu: fotografYolu(kullaniciId, kayit.id), fotografSirasi: 0 };
    }));
  return { anilar, toplam: mevcut.length, buAy: mevcut.filter(kayit => kayit.tarih >= ay && kayit.tarih < son).length };
}

async function yerelKaydiOku(kullaniciId: string, id: string) {
  if (!yerelAniId(id)) throw new Error('Anı bulunamadı.');
  const anahtar = hesapAnahtari(kullaniciId) + id;
  const saklama = await depo();
  const raw = await saklama.getItem(anahtar);
  if (!raw) throw new Error('Anı bulunamadı.');
  return { kayit: JSON.parse(raw) as Kayit, anahtar, saklama };
}

export async function yerelAniDetayi(kullaniciId: string, id: string) {
  const { kayit } = await yerelKaydiOku(kullaniciId, id);
  const { dosya } = await fotografDosyasi(kullaniciId, id);
  const ani: AniDetayi = { id, title: kayit.baslik, description: kayit.aciklama,
    memory_date: kayit.tarih, sphere_id: null, fotograflar: [
      { yol: fotografYolu(kullaniciId, id), url: dosya.exists ? dosya.uri : null },
    ] };
  return { ani, duygu: kayit.duygu };
}

export async function yerelAniGuncelle(kullaniciId: string, id: string, form: Omit<AniDuzenleme, 'kureId'>) {
  const hata = aniDuzenlemesiniDogrula({ ...form, kureId: 'koru' }, ['koru']);
  if (hata) throw new Error(hata);
  const { kayit, anahtar, saklama } = await yerelKaydiOku(kullaniciId, id);
  kayit.baslik = form.baslik.trim();
  kayit.aciklama = form.aciklama.trim() || null;
  kayit.tarih = form.tarih;
  await saklama.setItem(anahtar, JSON.stringify(kayit));
  return { id, title: kayit.baslik, description: kayit.aciklama, memory_date: kayit.tarih, sphere_id: null };
}

export async function yerelAniSil(kullaniciId: string, id: string, yol?: string) {
  if (yol !== fotografYolu(kullaniciId, id)) throw new Error('Fotoğraf yolu hesabınla eşleşmiyor.');
  const { dosya } = await fotografDosyasi(kullaniciId, id);
  if (dosya.exists) dosya.delete();
  await (await depo()).removeItem(hesapAnahtari(kullaniciId) + id);
}

/** Hesap silme sonrasında bu cihazda kalan yerel anı kayıtlarını temizler. */
export async function yerelHesabiTemizle(kullaniciId: string) {
  const onEk = hesapAnahtari(kullaniciId);
  const saklama = await depo();
  const anahtarlar = (await saklama.getAllKeys()).filter(key => key.startsWith(onEk));
  if (anahtarlar.length) await saklama.multiRemove(anahtarlar);
  const { Directory, Paths } = await import('expo-file-system');
  const dizin = new Directory(Paths.document, 'yerel-anilar', kullaniciId);
  if (dizin.exists) dizin.delete();
}
