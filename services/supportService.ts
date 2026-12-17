import { apiIstegi, ApiHatasi } from './apiClient';

export type DestekKategorisi = 'Öneri' | 'Şikâyet' | 'Tavsiye' | 'Teknik sorun' | 'Soru' | 'Diğer';

export async function destekGonder(kategori: DestekKategorisi, mesaj: string) {
  try {
    const sonuc = await apiIstegi<{ sent: boolean }>('/v1/support/feedback', {
      yontem: 'POST', govde: { category: kategori, message: mesaj.trim() },
    });
    if (sonuc?.sent !== true) throw new Error('Gönderim doğrulanamadı. Mesajınız formda kaldı.');
    return sonuc;
  } catch (sorun) {
    if (sorun instanceof ApiHatasi && sorun.durum === null) {
      throw new Error(sorun.belirsiz
        ? 'Gönderim doğrulanamadı. İnternet bağlantınızı kontrol edin. Destek sunucusuna ulaşılamıyor olabilir.'
        : 'Destek sunucusu adresi bu sürümde yapılandırılmamış veya geçersiz.');
    }
    throw sorun;
  }
}
