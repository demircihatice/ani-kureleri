import type { DestekKategorisi } from '../services/supportService';

export const DESTEK_GIZLILIK = 'Mesajınız ve size geri dönüş yapabilmemiz için gerekli hesap bilgileriniz destek ekibimize iletilir. Şifreniz ve fotoğraflarınız paylaşılmaz.';

export const DESTEK_ONAYLARI = {
  'Öneri': { baslik: 'Öneriniz iletildi!', aciklama: 'Öneriniz için teşekkür ederiz. Ekibimiz en kısa sürede değerlendirecektir.' },
  'Şikâyet': { baslik: 'Şikâyetiniz iletildi!', aciklama: 'Şikâyetiniz ekibimize ulaştı. En kısa sürede incelenecektir.' },
  'Tavsiye': { baslik: 'Tavsiyeniz iletildi!', aciklama: 'Değerli tavsiyeniz için teşekkür ederiz. Görüşleriniz bizim için önemli.' },
  'Teknik sorun': { baslik: 'Bildiriminiz iletildi!', aciklama: 'Bildirdiğiniz teknik sorun ekibimize ulaştı. En kısa sürede incelenecektir.' },
  'Soru': { baslik: 'Sorunuz iletildi!', aciklama: 'Sorunuz ekibimize ulaştı. En kısa sürede size geri dönüş yapılacaktır.' },
  'Diğer': { baslik: 'Mesajınız iletildi!', aciklama: 'Mesajınız için teşekkür ederiz. Ekibimiz en kısa sürede değerlendirecektir.' },
} satisfies Record<DestekKategorisi, { baslik: string; aciklama: string }>;

export const DESTEK_KONULARI = Object.keys(DESTEK_ONAYLARI) as DestekKategorisi[];
