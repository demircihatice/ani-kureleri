import { useEffect, useRef, useState } from 'react';
import { Linking, Modal, Pressable, Switch, Text, TextInput, View } from 'react-native';
import { Sayfa } from '../../components/Sayfa';
import { Dugme } from '../../components/Dugme';
import { AltGezinme } from '../../components/ui/AltGezinme';
import { ORTAK, RENKLER } from '../../constants/tema';
import { ProfilFotografi } from '../../components/ProfilFotografi';
import { useOturum } from '../../hooks/useOturum';
import { useGaleri } from '../../hooks/useGaleri';
import { cikisYap } from '../../services/authService';
import { authHataMesaji } from '../../lib/authDogrulama';
import { supabaseIstemcisiniAl } from '../../lib/supabase';
import { brightnessCommand, connectSphere, disconnectSphere, nativeSphere, observeSphereBattery, type SphereStatus } from '../../services/edgeSphere';

type Bolum = 'profil' | 'gizlilik' | 'bildirim' | 'kure' | 'yardim' | 'hakkinda' | null;
type BildirimTercihi = { pil: boolean; baglanti: boolean; hatirlatma: boolean };
const bildirimAnahtari = 'anikureleri:profil:bildirim-tercihleri';
const parlaklikAnahtari = 'anikureleri:profil:kure-parlakligi';

export default function ProfilEkrani() {
  const { oturum } = useOturum();
  const { veri, hata: veriHatasi, yenile, yukleniyor } = useGaleri(oturum?.user.id ?? '', 'tumu', true);
  const [avatarBekliyor, avatarBeklemeyiAyarla] = useState(false);
  const [bekliyor, bekliyorAyarla] = useState(false);
  const [hata, hataAyarla] = useState<string | null>(null);
  const [bolum, bolumAyarla] = useState<Bolum>(null);
  const [modal, modalAyarla] = useState<'ad' | 'sifre' | null>(null);
  const [kaydediyor, kaydediyorAyarla] = useState(false);
  const [adInput, adInputAyarla] = useState('');
  const [sifreInput, sifreInputAyarla] = useState('');
  const [gosterilenAd, gosterilenAdAyarla] = useState('');
  const [tercihler, tercihlerAyarla] = useState<BildirimTercihi>({ pil: true, baglanti: true, hatirlatma: false });
  const [kureDurumu, kureDurumuAyarla] = useState<SphereStatus>('idle');
  const [pil, pilAyarla] = useState<number | null>(null);
  const [parlaklik, parlaklikAyarla] = useState(100);
  const [kureHatasi, kureHatasiAyarla] = useState<string | null>(null);
  const istekSuruyor = useRef(false);
  const metadataAdi = oturum?.user.user_metadata.full_name;
  const varsayilanAd = typeof metadataAdi === 'string' && metadataAdi.trim() ? metadataAdi : 'Ad belirtilmedi';
  const ad = gosterilenAd || varsayilanAd;

  useEffect(() => { gosterilenAdAyarla(''); }, [oturum?.user.id]);
  useEffect(() => {
    if (bolum !== 'bildirim') return;
    void import('@react-native-async-storage/async-storage').then(({ default: depo }) => depo.getItem(bildirimAnahtari)
      .then(raw => { if (raw) tercihlerAyarla(eski => ({ ...eski, ...JSON.parse(raw) })); }).catch(() => {}));
  }, [bolum]);
  useEffect(() => {
    if (bolum !== 'kure') return;
    void import('@react-native-async-storage/async-storage').then(({ default: depo }) => depo.getItem(parlaklikAnahtari)
      .then(raw => { const value = raw === null ? 100 : Number(raw); if (Number.isFinite(value)) parlaklikAyarla(Math.max(0, Math.min(100, Math.round(value)))); }).catch(() => {}));
    const sphere = nativeSphere();
    if (!sphere) return;
    let aktif = true;
    void sphere.status().then(durum => { if (aktif) kureDurumuAyarla(durum); }).catch(() => {});
    const durumDinleyici = sphere.addListener('onStatus', ({ state }) => { if (aktif) { kureDurumuAyarla(state); if (state !== 'connected') pilAyarla(null); } });
    const pilDinleyici = observeSphereBattery(level => { if (aktif) pilAyarla(level); });
    return () => { aktif = false; durumDinleyici.remove(); pilDinleyici?.(); };
  }, [bolum]);

  async function cik() {
    if (istekSuruyor.current) return;
    istekSuruyor.current = true; bekliyorAyarla(true); hataAyarla(null);
    try { await cikisYap(); }
    catch (sorun) { hataAyarla(authHataMesaji(sorun)); }
    finally { istekSuruyor.current = false; bekliyorAyarla(false); }
  }
  async function adKaydet() {
    const yeniAd = adInput.trim();
    if (yeniAd.length < 2) { hataAyarla('Ad soyad en az iki karakter olmalı.'); return; }
    kaydediyorAyarla(true); hataAyarla(null);
    const { data, error } = await supabaseIstemcisiniAl().auth.updateUser({ data: { full_name: yeniAd } });
    kaydediyorAyarla(false);
    if (error || data.user?.user_metadata.full_name !== yeniAd) { hataAyarla('Ad soyad kaydedilemedi.'); return; }
    gosterilenAdAyarla(yeniAd); modalAyarla(null);
  }
  async function sifreKaydet() {
    if (sifreInput.length < 8) { hataAyarla('Şifre en az 8 karakter olmalı.'); return; }
    kaydediyorAyarla(true); hataAyarla(null);
    const { error } = await supabaseIstemcisiniAl().auth.updateUser({ password: sifreInput });
    kaydediyorAyarla(false);
    if (error) { hataAyarla('Şifre değiştirilemedi.'); return; }
    sifreInputAyarla(''); modalAyarla(null);
  }
  async function tercihDegistir(alan: keyof BildirimTercihi) {
    const yeni = { ...tercihler, [alan]: !tercihler[alan] };
    tercihlerAyarla(yeni);
    const depo = (await import('@react-native-async-storage/async-storage')).default;
    await depo.setItem(bildirimAnahtari, JSON.stringify(yeni));
  }
  async function kureyeBaglan() {
    const sphere = nativeSphere();
    if (!sphere) { kureHatasiAyarla('Küre bağlantısı yalnızca Android cihazda kullanılabilir.'); return; }
    kureHatasiAyarla(null); kureDurumuAyarla('connecting');
    try { await connectSphere(sphere); kureDurumuAyarla('connected'); await sphere.send(brightnessCommand(parlaklik)); }
    catch (sorun) { kureDurumuAyarla('idle'); kureHatasiAyarla(sorun instanceof Error ? sorun.message : 'Küreye bağlanılamadı.'); }
  }
  async function parlakligiAyarla(value: number) {
    const yeni = Math.max(0, Math.min(100, Math.round(value)));
    parlaklikAyarla(yeni);
    const depo = (await import('@react-native-async-storage/async-storage')).default;
    await depo.setItem(parlaklikAnahtari, String(yeni));
    const sphere = nativeSphere();
    if (kureDurumu === 'connected' && sphere) {
      try { await sphere.send(brightnessCommand(yeni)); }
      catch (sorun) { kureHatasiAyarla(sorun instanceof Error ? sorun.message : 'Parlaklık gönderilemedi.'); }
    }
  }
  async function kureBaglantisiniKes() {
    const sphere = nativeSphere();
    if (!sphere) return;
    try { await disconnectSphere(sphere); kureDurumuAyarla('idle'); pilAyarla(null); }
    catch (sorun) { kureHatasiAyarla(sorun instanceof Error ? sorun.message : 'Küre bağlantısı kesilemedi.'); }
  }
  function bolumAc(yeni: Exclude<Bolum, null>) { bolumAyarla(bolum === yeni ? null : yeni); }
  const menu = [
    { id: 'profil' as const, baslik: 'Profil Bilgileri', durum: 'Düzenlenebilir' },
    { id: 'gizlilik' as const, baslik: 'Gizlilik ve Güvenlik', durum: 'Bilgiler' },
    { id: 'bildirim' as const, baslik: 'Bildirimler', durum: 'Tercihler' },
    { id: 'kure' as const, baslik: 'Küre Bağlantısı', durum: kureDurumu === 'connected' ? 'Bağlı' : 'Bağlı değil' },
    { id: 'yardim' as const, baslik: 'Yardım ve Destek', durum: 'Aç' },
    { id: 'hakkinda' as const, baslik: 'Uygulama Hakkında', durum: 'Aç' },
  ];
  return <Sayfa alt={<AltGezinme etkin="/profil" />}>
    <Text accessibilityRole="header" style={ORTAK.baslik}>Profil</Text>
    <View style={{ alignItems: 'center', gap: 10, paddingVertical: 20 }}>
      <ProfilFotografi key={oturum?.user.id} kullaniciId={oturum?.user.id ?? ''} yol={oturum?.user.user_metadata.avatar_path} ad={ad} beklemeDegisti={avatarBeklemeyiAyarla} />
      <Text style={[ORTAK.baslik, { fontSize: 23 }]}>{ad}</Text><Text style={ORTAK.metin}>{oturum?.user.email}</Text>
    </View>
    <View style={{ flexDirection: 'row', gap: 8 }}>{[
      { ad: 'Toplam Anı', deger: veri?.toplam ?? '—' }, { ad: 'Bu Ay', deger: veri?.buAy ?? '—' },
    ].map((bilgi) => <View key={bilgi.ad} style={[ORTAK.kart, { flex: 1, padding: 12, alignItems: 'center' }]}><Text style={[ORTAK.baslik, { fontSize: 25 }]}>{bilgi.deger}</Text><Text style={[ORTAK.metin, { fontSize: 11, textAlign: 'center' }]}>{bilgi.ad}</Text></View>)}</View>
    {veriHatasi && <><Text accessibilityRole="alert" style={ORTAK.hata}>{veriHatasi}</Text><Dugme baslik="Özeti yenile" ikincil bekliyor={yukleniyor} tiklaninca={yenile} /></>}
    <View style={ORTAK.kart}>{menu.map(({ id, baslik, durum }, sira) => <View key={id}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: bolum === id }} onPress={() => bolumAc(id)} style={[stiller.menuSatiri, sira < menu.length - 1 && { borderBottomWidth: bolum === id ? 0 : 1 }]}>
        <Text style={ORTAK.etiket}>{baslik}</Text><Text style={ORTAK.metin}>{durum}</Text>
      </Pressable>
      {bolum === id && <View style={stiller.detay}>{id === 'profil' && <>
        <Dugme baslik="Ad soyadı düzenle" ikincil tiklaninca={() => { adInputAyarla(ad === 'Ad belirtilmedi' ? '' : ad); modalAyarla('ad'); }} />
        <Dugme baslik="Şifre değiştir" ikincil tiklaninca={() => modalAyarla('sifre')} />
        <Text style={ORTAK.metin}>E-posta: {oturum?.user.email ?? '—'}</Text>
      </>}
      {id === 'gizlilik' && <>
        <Text style={ORTAK.metin}>Anı fotoğrafları, seçtiğin kaydetme yöntemine göre cihazda veya hesabının güvenli depolama alanında saklanır. Duygu düzeltmeleri ayrı geri bildirim olarak tutulur.</Text>
        <Dugme baslik="Uygulama izinlerini yönet" ikincil tiklaninca={() => void Linking.openSettings()} />
        <Text style={ORTAK.metin}>Anı silme işlemi şu anda galerideki anı ayrıntısından yapılır. Hesap silme için bu sürümde güvenli sunucu işlemi bulunmuyor; bu nedenle yanlışlıkla silme mesajı göstermiyoruz.</Text>
      </>}
      {id === 'bildirim' && <>
        {([['pil', 'Küre pili düşük olduğunda uyar'], ['baglanti', 'Küre bağlantısı kesildiğinde uyar'], ['hatirlatma', 'Anı hatırlatmaları']] as const).map(([alan, etiket]) => <View key={alan} style={stiller.tercih}><Text style={ORTAK.metin}>{etiket}</Text><Switch value={tercihler[alan]} onValueChange={() => void tercihDegistir(alan)} /></View>)}
        <Text style={ORTAK.metin}>Tercihler bu cihazda saklanır. Sistem bildirimi için uygulama bildirim izni gerekir.</Text>
      </>}
      {id === 'kure' && <>
        <Text style={ORTAK.metin}>Durum: {kureDurumu === 'connected' ? 'Bağlı' : kureDurumu === 'connecting' ? 'Bağlanıyor…' : 'Bağlı değil'}</Text>
        <Text style={ORTAK.metin}>Pil: {kureDurumu === 'connected' && pil !== null ? `%${pil}` : '--'}</Text>
        {kureDurumu !== 'connected' && <Dugme baslik="Küreye bağlan" bekliyor={kureDurumu === 'connecting'} tiklaninca={() => void kureyeBaglan()} />}
        {kureDurumu === 'connected' && <>
          <View style={stiller.parlaklikBaslik}><Text style={ORTAK.etiket}>LED parlaklığı</Text><Text style={ORTAK.metin}>%{parlaklik}</Text></View>
          <Pressable accessibilityRole="adjustable" accessibilityLabel="LED parlaklığı" accessibilityValue={{ min: 0, max: 100, now: parlaklik }} disabled={kureDurumu !== 'connected'} onPress={(event) => void parlakligiAyarla(event.nativeEvent.locationX / 280 * 100)} style={stiller.kaydirici}>
            <View style={[stiller.kaydiriciDolgu, { width: `${parlaklik}%` }]} /><View style={[stiller.kaydiriciNokta, { left: `${Math.max(0, Math.min(96, parlaklik))}%` }]} />
          </Pressable>
          <View style={stiller.parlaklikDugmeleri}><Dugme baslik="Işığı test et" ikincil tiklaninca={() => void nativeSphere()?.send('analyzing')} /><Dugme baslik="Işığı söndür" ikincil tiklaninca={() => void nativeSphere()?.send('off')} /></View>
          <Dugme baslik="Bağlantıyı kes" ikincil tiklaninca={() => void kureBaglantisiniKes()} />
        </>}
        {kureHatasi && <Text accessibilityRole="alert" style={ORTAK.hata}>{kureHatasi}</Text>}
        <Text style={ORTAK.metin}>Uygulamadaki %0–100 değeri, donanımın güvenli %0–20 LED parlaklık aralığına eşlenir.</Text>
      </>}
      {id === 'yardim' && <Text style={ORTAK.metin}>NFC rehberi, Bluetooth bağlantı sorunları, şarj ve pil bilgileri, duygu renkleri ve görüntü işleme açıklaması burada gösterilir. Aleksitimi seçeneği klinik teşhis değildir; uygulamadaki sembolik bir kategoridir.</Text>}
      {id === 'hakkinda' && <Text style={ORTAK.metin}>Anı Küreleri, anıları görsel duygu analiziyle düzenlemeye ve seçilen duyguyu fiziksel küreyle ilişkilendirmeye yönelik akademik bir projedir. Sürüm: 1.0.0.</Text>}
      </View>}
    </View>)}</View>
    {hata && <Text accessibilityRole="alert" style={ORTAK.hata}>{hata}</Text>}
    <Dugme baslik="Çıkış Yap" bekliyor={bekliyor} devreDisi={avatarBekliyor} tiklaninca={() => void cik()} />
    <Modal visible={modal !== null} transparent animationType="fade" onRequestClose={() => modalAyarla(null)}>
      <View style={stiller.modalArka}><View style={stiller.modalKutu}>
        <Text style={[ORTAK.baslik, { fontSize: 22 }]}>{modal === 'ad' ? 'Ad soyadı düzenle' : 'Şifre değiştir'}</Text>
        {modal === 'ad' ? <TextInput autoFocus value={adInput} onChangeText={adInputAyarla} placeholder="Ad soyad" style={ORTAK.girdi} /> : <TextInput autoFocus secureTextEntry value={sifreInput} onChangeText={sifreInputAyarla} placeholder="Yeni şifre" style={ORTAK.girdi} />}
        <Dugme baslik="Kaydet" bekliyor={kaydediyor} tiklaninca={() => void (modal === 'ad' ? adKaydet() : sifreKaydet())} />
        <Dugme baslik="Vazgeç" ikincil tiklaninca={() => modalAyarla(null)} />
      </View></View>
    </Modal>
  </Sayfa>;
}

const stiller = {
  menuSatiri: { flexDirection: 'row' as const, justifyContent: 'space-between' as const, alignItems: 'center' as const, paddingVertical: 10, borderColor: RENKLER.kenar },
  detay: { gap: 10, paddingBottom: 14, paddingTop: 2 },
  tercih: { minHeight: 48, flexDirection: 'row' as const, alignItems: 'center' as const, justifyContent: 'space-between' as const },
  parlaklikBaslik: { flexDirection: 'row' as const, justifyContent: 'space-between' as const, alignItems: 'center' as const },
  kaydirici: { height: 34, borderRadius: 17, backgroundColor: RENKLER.yumusak, justifyContent: 'center' as const, overflow: 'hidden' as const },
  kaydiriciDolgu: { position: 'absolute' as const, left: 0, top: 0, bottom: 0, backgroundColor: RENKLER.ana },
  kaydiriciNokta: { position: 'absolute' as const, top: 7, width: 20, height: 20, marginLeft: -10, borderRadius: 10, backgroundColor: RENKLER.yuzey, borderWidth: 2, borderColor: RENKLER.ana },
  parlaklikDugmeleri: { flexDirection: 'row' as const, gap: 8 },
  modalArka: { flex: 1, justifyContent: 'center' as const, padding: 20, backgroundColor: 'rgba(0,0,0,.35)' },
  modalKutu: { gap: 14, padding: 20, borderRadius: 20, backgroundColor: RENKLER.yuzey },
};
