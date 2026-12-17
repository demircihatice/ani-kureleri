import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Linking, Modal, ScrollView, Pressable, Switch, Text, TextInput, useColorScheme, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';
import { router } from 'expo-router';
import { Sayfa } from '../../components/Sayfa';
import { Dugme } from '../../components/Dugme';
import { AltGezinme } from '../../components/ui/AltGezinme';
import { ORTAK, RENKLER } from '../../constants/tema';
import { ProfilFotografi } from '../../components/ProfilFotografi';
import { HesapSilmeOnayi } from '../../components/HesapSilmeOnayi';
import { useOturum } from '../../hooks/useOturum';
import { useGaleri } from '../../hooks/useGaleri';
import { cikisYap } from '../../services/authService';
import { authHataMesaji } from '../../lib/authDogrulama';
import { supabaseIstemcisiniAl } from '../../lib/supabase';
import { brightnessCommand, connectSphere, disconnectSphere, getSphereStatus, nativeSphere, observeSphereBattery, subscribeSphereStatus, type SphereStatus } from '../../services/edgeSphere';
import { hesabimiSil } from '../../services/accountService';
import { destekGonder, type DestekKategorisi } from '../../services/supportService';
import { DESTEK_GIZLILIK, DESTEK_KONULARI, DESTEK_ONAYLARI } from '../../constants/destekMetinleri';
import { yerelHesabiTemizle } from '../../services/localMemoryService';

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
  const [bilgi, bilgiAyarla] = useState<string | null>(null);
  const [bolum, bolumAyarla] = useState<Bolum>(null);
  const [modal, modalAyarla] = useState<'ad' | 'sifre' | 'sil' | 'silOnay' | 'destek' | 'destekOnay' | null>(null);
  const silmeModalinda = modal === 'sil' || modal === 'silOnay';
  const silmeBekliyor = useRef(false);
  const [hesapSilindi, hesapSilindiAyarla] = useState(false);
  const [kaydediyor, kaydediyorAyarla] = useState(false);
  const [adInput, adInputAyarla] = useState('');
  const [sifreInput, sifreInputAyarla] = useState('');
  const [destekKategori, destekKategoriAyarla] = useState<DestekKategorisi | null>(null);
  const [konularAcik, konulariAc] = useState(false);
  const [iletilenKonu, iletilenKonuyuAyarla] = useState<DestekKategorisi | null>(null);
  const koyu = useColorScheme() === 'dark';
  const destekPaleti = koyu
    ? { yuzey: '#202020', yazi: '#FFFFFF', soluk: '#C8C8C8', girdi: '#2C2C2C', kenar: '#777777', hata: '#FFB4B4' }
    : { yuzey: RENKLER.yuzey, yazi: RENKLER.yazi, soluk: RENKLER.ikincil, girdi: '#FAFAFA', kenar: RENKLER.kenar, hata: RENKLER.tehlike };
  const destekOnayi = iletilenKonu && DESTEK_ONAYLARI[iletilenKonu];
  const [destekMesaji, destekMesajiAyarla] = useState('');
  const [gosterilenAd, gosterilenAdAyarla] = useState('');
  const [tercihler, tercihlerAyarla] = useState<BildirimTercihi>({ pil: true, baglanti: true, hatirlatma: false });
  const [kureDurumu, kureDurumuAyarla] = useState<SphereStatus>(() => getSphereStatus());
  const [pil, pilAyarla] = useState<number | null>(null);
  const [parlaklik, parlaklikAyarla] = useState(100);
  const [kureHatasi, kureHatasiAyarla] = useState<string | null>(null);
  const istekSuruyor = useRef(false);
  const metadataAdi = oturum?.user.user_metadata.full_name;
  const varsayilanAd = typeof metadataAdi === 'string' && metadataAdi.trim() ? metadataAdi : 'Ad belirtilmedi';
  const ad = gosterilenAd || varsayilanAd;

  useEffect(() => { gosterilenAdAyarla(''); }, [oturum?.user.id]);
  useEffect(() => subscribeSphereStatus(state => {
    kureDurumuAyarla(state);
    if (state !== 'connected') pilAyarla(null);
  }), []);
  useEffect(() => {
    if (bolum !== 'bildirim') return;
    void import('@react-native-async-storage/async-storage').then(({ default: depo }) => depo.getItem(bildirimAnahtari)
      .then(raw => { if (raw) tercihlerAyarla(eski => ({ ...eski, ...JSON.parse(raw) })); }).catch(() => {}));
  }, [bolum]);
  useEffect(() => {
    if (bolum !== 'kure') return;
    void import('@react-native-async-storage/async-storage').then(({ default: depo }) => depo.getItem(parlaklikAnahtari)
      .then(raw => { const value = raw === null ? 100 : Number(raw); if (Number.isFinite(value)) parlaklikAyarla(Math.max(0, Math.min(100, Math.round(value)))); }).catch(() => {}));
    if (!nativeSphere()) return;
    let aktif = true;
    const pilDinleyici = observeSphereBattery(level => { if (aktif) pilAyarla(level); });
    return () => { aktif = false; pilDinleyici?.(); };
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
  async function hesabıSil() {
    const kullaniciId = oturum?.user.id;
    if (modal !== 'silOnay' || silmeBekliyor.current || !kullaniciId) return;
    silmeBekliyor.current = true;
    let sunucudaSilindi = hesapSilindi;
    kaydediyorAyarla(true); hataAyarla(null);
    try {
      if (!sunucudaSilindi) {
        const sonuc = await hesabimiSil('HESABIMI SİL');
        if (sonuc?.deleted !== true) throw new Error('Hesabın silindiği doğrulanamadı. Lütfen tekrar dene.');
        sunucudaSilindi = true;
        hesapSilindiAyarla(true);
      }
      const sphereToDisconnect = nativeSphere();
      if (sphereToDisconnect) { try { await disconnectSphere(sphereToDisconnect); } catch { /* BLE yoksa oturum yine sonlandırılır. */ } }
      await yerelHesabiTemizle(kullaniciId);
      await cikisYap();
      modalAyarla(null);
      router.replace('/giris');
    } catch (sorun) {
      hataAyarla(sunucudaSilindi ? 'Bu cihazdaki temizlik veya çıkış tamamlanamadı. Lütfen tekrar dene.'
        : sorun instanceof Error ? sorun.message : 'Hesap silinemedi. Lütfen tekrar dene.');
    }
    finally { silmeBekliyor.current = false; kaydediyorAyarla(false); }
  }
  const destekBekliyor = useRef(false);
  async function destekMesajiGonder() {
    if (destekBekliyor.current) return;
    const konu = destekKategori;
    if (!konu) { hataAyarla('Önce bir konu seç.'); return; }
    if (destekMesaji.trim().length < 3) { hataAyarla('Mesajınız en az 3 karakter olmalı.'); return; }
    if (destekMesaji.trim().length > 4000) { hataAyarla('Mesajınız en fazla 4000 karakter olabilir.'); return; }
    destekBekliyor.current = true;
    konulariAc(false);
    kaydediyorAyarla(true); hataAyarla(null);
    try {
      await destekGonder(konu, destekMesaji.trim());
      iletilenKonuyuAyarla(konu);
      destekMesajiAyarla(''); destekKategoriAyarla(null); modalAyarla('destekOnay');
    }
    catch (sorun) { hataAyarla(sorun instanceof Error ? sorun.message : 'Mesajınız gönderilemedi. Lütfen tekrar deneyin.'); }
    finally { destekBekliyor.current = false; kaydediyorAyarla(false); }
  }
  function destekAc() {
    konulariAc(false);
    destekKategoriAyarla(null);
    destekMesajiAyarla('');
    hataAyarla(null);
    bilgiAyarla(null);
    modalAyarla('destek');
  }
  function modalKapat() {
    if (destekBekliyor.current || silmeBekliyor.current || (silmeModalinda && hesapSilindi)) return;
    if (silmeModalinda) hataAyarla(null);
    if (modal === 'destek') {
      hataAyarla(null);
      destekKategoriAyarla(null);
      destekMesajiAyarla('');
    }
    if (modal === 'destekOnay') iletilenKonuyuAyarla(null);
    modalAyarla(null);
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
    { id: 'kure' as const, baslik: 'Küre Bağlantısı', durum: kureDurumu === 'connected' ? 'Küre bağlı' : 'Bağlı değil' },
    { id: 'yardim' as const, baslik: 'Yardım ve Destek', durum: '' },
    { id: 'hakkinda' as const, baslik: 'Uygulama Hakkında', durum: '' },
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
      <Pressable accessibilityRole="button" accessibilityState={id === 'yardim' ? undefined : { expanded: bolum === id }} onPress={() => id === 'yardim' ? destekAc() : bolumAc(id)} style={[stiller.menuSatiri, sira < menu.length - 1 && { borderBottomWidth: bolum === id ? 0 : 1 }]}>
        <Text style={ORTAK.etiket}>{baslik}</Text><View style={stiller.menuSag}><Text style={ORTAK.metin}>{durum}</Text><Ionicons name={id === 'yardim' ? 'chevron-forward' : bolum === id ? 'chevron-up' : 'chevron-down'} size={18} color={RENKLER.ikincil} /></View>
      </Pressable>
      {bolum === id && <View style={stiller.detay}>{id === 'profil' && <>
        <Dugme baslik="Ad soyadı düzenle" ikincil kompakt tiklaninca={() => { adInputAyarla(ad === 'Ad belirtilmedi' ? '' : ad); modalAyarla('ad'); }} />
        <Dugme baslik="Şifre değiştir" ikincil kompakt tiklaninca={() => modalAyarla('sifre')} />
      </>}
      {id === 'gizlilik' && <>
        <Text style={ORTAK.metin}>Anılarınız, tercih ettiğiniz kayıt yöntemine göre cihazınızda veya hesabınıza bağlı depolama alanında saklanır. Fotoğraflarınız, duygu seçimleriniz ve kişisel bilgilerinizin yönetimi sizin kontrolünüzdedir.</Text>
        <Dugme baslik="Uygulama izinlerini yönet" ikincil tiklaninca={() => void Linking.openSettings()} />
      </>}
      {id === 'bildirim' && <>
        {([['pil', 'Küre pili düşük olduğunda uyar'], ['baglanti', 'Küre bağlantısı kesildiğinde uyar'], ['hatirlatma', 'Anı hatırlatmaları']] as const).map(([alan, etiket]) => <View key={alan} style={stiller.tercih}><Text style={ORTAK.metin}>{etiket}</Text><Switch value={tercihler[alan]} onValueChange={() => void tercihDegistir(alan)} trackColor={{ false: RENKLER.kenar, true: RENKLER.ana }} thumbColor={RENKLER.yuzey} /></View>)}
        <Text style={ORTAK.metin}>Tercihler bu cihazda saklanır. Sistem bildirimi için uygulama bildirim izni gerekir.</Text>
      </>}
      {id === 'kure' && <>
        <Text style={ORTAK.metin}>Durum: {kureDurumu === 'connected' ? 'Bağlı' : kureDurumu === 'connecting' ? 'Bağlanıyor…' : 'Bağlı değil'}</Text>
        <Text style={ORTAK.metin}>Pil: {kureDurumu === 'connected' && pil !== null ? `%${pil}` : '--'}</Text>
        {kureDurumu !== 'connected' && <Dugme baslik="Küreye bağlan" ikincil kompakt bekliyor={kureDurumu === 'connecting'} tiklaninca={() => void kureyeBaglan()} />}
        {kureDurumu === 'connected' && <>
          <View style={stiller.parlaklikBaslik}><Text style={ORTAK.etiket}>LED parlaklığı</Text><Text style={ORTAK.metin}>%{parlaklik}</Text></View>
          <Pressable accessibilityRole="adjustable" accessibilityLabel="LED parlaklığı" accessibilityValue={{ min: 0, max: 100, now: parlaklik }} disabled={kureDurumu !== 'connected'} onPress={(event) => void parlakligiAyarla(event.nativeEvent.locationX / 280 * 100)} style={stiller.kaydirici}>
            <View style={[stiller.kaydiriciDolgu, { width: `${parlaklik}%` }]} /><View style={[stiller.kaydiriciNokta, { left: `${Math.max(0, Math.min(96, parlaklik))}%` }]} />
          </Pressable>
          <View style={stiller.parlaklikDugmeleri}><Dugme baslik="Işığı test et" ikincil tiklaninca={() => void nativeSphere()?.send('analyzing')} /><Dugme baslik="Işığı söndür" ikincil tiklaninca={() => void nativeSphere()?.send('off')} /></View>
          <Dugme baslik="Bağlantıyı kes" ikincil tiklaninca={() => void kureBaglantisiniKes()} />
        </>}
        {kureHatasi && <Text accessibilityRole="alert" style={ORTAK.hata}>{kureHatasi}</Text>}
      </>}
      {id === 'hakkinda' && <Text style={ORTAK.metin}>Anı Küreleri, anılarınızı yalnızca görüntülerle değil, onlara eşlik eden duygularla da saklamanızı sağlayan bir uygulamadır. Fotoğraflarınızı görsel analiz yardımıyla anlamlandırabilir, kendi duygu seçimlerinizi yapabilir ve anılarınızı kişisel galerinizde biriktirebilirsiniz. NFC teknolojisiyle bağlantı kuran fiziksel anı küresi ise seçtiğiniz duyguları renklerle ifade ederek dijital anılarınızı fiziksel bir deneyime dönüştürür.</Text>}
      </View>}
    </View>)}</View>
    {bilgi && <Text accessibilityLiveRegion="polite" style={stiller.bilgi}>{bilgi}</Text>}
    {modal !== 'destek' && !silmeModalinda && hata && <Text accessibilityRole="alert" style={ORTAK.hata}>{hata}</Text>}
    <View style={{ gap: 12 }}>
      <Dugme baslik="Çıkış Yap" bekliyor={bekliyor} devreDisi={avatarBekliyor} tiklaninca={() => void cik()} />
      <Dugme baslik="Hesabımı Sil" tehlikeli koyuTehlike={koyu} devreDisi={bekliyor}
        simge={<Ionicons name="trash-outline" size={18} color={koyu ? '#FFB4B4' : RENKLER.tehlike} accessible={false} />}
        tiklaninca={() => { hataAyarla(null); modalAyarla('sil'); }} />
    </View>
    <Modal visible={modal !== null} transparent animationType="fade" onRequestClose={modalKapat}>
      <View style={stiller.modalArka}><View accessibilityViewIsModal style={[stiller.modalKutu,
        silmeModalinda && { maxHeight: '100%', maxWidth: 396, width: '100%', alignSelf: 'center', backgroundColor: destekPaleti.yuzey },
        (modal === 'destek' || modal === 'destekOnay') && { backgroundColor: destekPaleti.yuzey }]}>
        {silmeModalinda ? <HesapSilmeOnayi sonAdim={modal === 'silOnay'} bekliyor={kaydediyor} koyu={koyu}
          hesapSilindi={hesapSilindi} hata={hata} kapat={modalKapat}
          devam={modal === 'sil' ? () => modalAyarla('silOnay') : () => void hesabıSil()} />
        : modal === 'destek' ? <ScrollView keyboardShouldPersistTaps="handled" style={{ flexShrink: 1 }} contentContainerStyle={{ gap: 14 }}>
          <Text style={[ORTAK.baslik, { fontSize: 22, color: destekPaleti.yazi }]}>Yardım ve Destek</Text>
          <View style={{ gap: 6 }}>
            <Text style={[ORTAK.etiket, { color: destekPaleti.yazi }]}>Konu</Text>
            <Pressable accessibilityRole="button" accessibilityLabel={destekKategori ?? 'Konu seçiniz'}
              accessibilityState={{ expanded: konularAcik, disabled: kaydediyor }} disabled={kaydediyor}
              onPress={() => konulariAc(acik => !acik)}
              style={[ORTAK.girdi, stiller.konuSatiri, { backgroundColor: destekPaleti.girdi, borderColor: destekPaleti.kenar }]}>
              <Text style={{ color: destekKategori ? destekPaleti.yazi : destekPaleti.soluk }}>{destekKategori ?? 'Konu seçiniz'}</Text>
              <Ionicons name={konularAcik ? 'chevron-up' : 'chevron-down'} size={18} color={destekPaleti.yazi} />
            </Pressable>
            {konularAcik && <View style={[stiller.konuListesi, { borderColor: destekPaleti.kenar }]}>
              {DESTEK_KONULARI.map(kategori => <Pressable key={kategori} accessibilityRole="radio"
                accessibilityState={{ checked: destekKategori === kategori }}
                onPress={() => { destekKategoriAyarla(kategori); konulariAc(false); }}
                style={[stiller.konuSecenegi, destekKategori === kategori && { backgroundColor: destekPaleti.girdi }]}>
                <Text style={{ color: destekPaleti.yazi }}>{kategori}</Text>
              </Pressable>)}
            </View>}
          </View>
          <TextInput editable={!kaydediyor} value={destekMesaji} onChangeText={destekMesajiAyarla}
            placeholder="Mesajınızı buraya yazın..." placeholderTextColor={destekPaleti.soluk} multiline numberOfLines={5}
            style={[ORTAK.girdi, { minHeight: 110, textAlignVertical: 'top', color: destekPaleti.yazi, backgroundColor: destekPaleti.girdi, borderColor: destekPaleti.kenar }]} />
          <Text style={[ORTAK.metin, { color: destekPaleti.soluk }]}>{DESTEK_GIZLILIK}</Text>
          {hata && <Text accessibilityRole="alert" accessibilityLiveRegion="assertive" style={[ORTAK.hata, { color: destekPaleti.hata }]}>{hata}</Text>}
          {koyu ? <Pressable accessibilityRole="button" accessibilityLabel="Gönder"
            accessibilityState={{ busy: kaydediyor, disabled: kaydediyor }} disabled={kaydediyor}
            onPress={() => void destekMesajiGonder()} style={[stiller.destekDugmesi, { backgroundColor: '#F5F5F5' }]}>
            {kaydediyor ? <ActivityIndicator color="#111111" /> : <Text style={stiller.koyuGonderYazisi}>Gönder</Text>}
          </Pressable> : <Dugme baslik="Gönder" bekliyor={kaydediyor} tiklaninca={() => void destekMesajiGonder()} />}
        </ScrollView> : modal === 'destekOnay' && destekOnayi ? <ScrollView style={{ flexShrink: 1 }}
          contentContainerStyle={stiller.onayIcerigi}>
          <View style={[stiller.onayDairesi, { borderColor: destekPaleti.yazi }]}>
            <Ionicons name="checkmark" size={28} color={destekPaleti.yazi} />
          </View>
          <Text accessibilityRole="header" style={[ORTAK.baslik, stiller.onayBaslik, { color: destekPaleti.yazi }]}>{destekOnayi.baslik}</Text>
          <Text style={[ORTAK.metin, { textAlign: 'center', color: destekPaleti.soluk }]}>{destekOnayi.aciklama}</Text>
          <View style={{ minWidth: 112 }}><Dugme baslik="Tamam" ikincil={koyu} tiklaninca={modalKapat} /></View>
        </ScrollView> : <>
          <Text style={[ORTAK.baslik, { fontSize: 22 }]}>{modal === 'ad' ? 'Ad soyadı düzenle' : 'Şifre değiştir'}</Text>
          {modal === 'ad' ? <TextInput autoFocus value={adInput} onChangeText={adInputAyarla} placeholder="Ad soyad" style={ORTAK.girdi} /> : <TextInput autoFocus secureTextEntry value={sifreInput} onChangeText={sifreInputAyarla} placeholder="Yeni şifre" style={ORTAK.girdi} />}
          <Dugme baslik="Kaydet" bekliyor={kaydediyor} tiklaninca={() => void (modal === 'ad' ? adKaydet() : sifreKaydet())} />
        </>}
        {modal !== 'destekOnay' && !silmeModalinda && <Dugme baslik="Vazgeç" ikincil devreDisi={modal === 'destek' && kaydediyor} tiklaninca={modalKapat} />}
      </View></View>
    </Modal>
  </Sayfa>;
}

const stiller = {
  menuSatiri: { flexDirection: 'row' as const, justifyContent: 'space-between' as const, alignItems: 'center' as const, paddingVertical: 10, borderColor: RENKLER.kenar },
  menuSag: { flexDirection: 'row' as const, alignItems: 'center' as const, gap: 5 },
  detay: { gap: 10, paddingBottom: 14, paddingTop: 2 },
  tercih: { minHeight: 48, flexDirection: 'row' as const, alignItems: 'center' as const, justifyContent: 'space-between' as const },
  parlaklikBaslik: { flexDirection: 'row' as const, justifyContent: 'space-between' as const, alignItems: 'center' as const },
  kaydirici: { height: 34, borderRadius: 17, backgroundColor: RENKLER.yumusak, justifyContent: 'center' as const, overflow: 'hidden' as const },
  kaydiriciDolgu: { position: 'absolute' as const, left: 0, top: 0, bottom: 0, backgroundColor: RENKLER.ana },
  kaydiriciNokta: { position: 'absolute' as const, top: 7, width: 20, height: 20, marginLeft: -10, borderRadius: 10, backgroundColor: RENKLER.yuzey, borderWidth: 2, borderColor: RENKLER.ana },
  parlaklikDugmeleri: { flexDirection: 'row' as const, gap: 8 },
  modalArka: { flex: 1, justifyContent: 'center' as const, padding: 20, backgroundColor: 'rgba(0,0,0,.35)' },
  modalKutu: { gap: 14, padding: 20, borderRadius: 20, backgroundColor: RENKLER.yuzey },
  konuSatiri: { flexDirection: 'row' as const, alignItems: 'center' as const, justifyContent: 'space-between' as const },
  konuListesi: { borderWidth: 1, borderRadius: 16, overflow: 'hidden' as const },
  konuSecenegi: { minHeight: 44, justifyContent: 'center' as const, paddingHorizontal: 14 },
  onayIcerigi: { alignItems: 'center' as const, gap: 14, paddingVertical: 6 },
  onayDairesi: { width: 52, height: 52, borderRadius: 26, borderWidth: 1, alignItems: 'center' as const, justifyContent: 'center' as const },
  onayBaslik: { fontSize: 22, textAlign: 'center' as const },
  destekDugmesi: { borderRadius: 18, minHeight: 52, padding: 14, alignItems: 'center' as const, justifyContent: 'center' as const },
  koyuGonderYazisi: { fontSize: 16, fontWeight: '600' as const, color: '#111111' },
  bilgi: { color: RENKLER.anaKoyu, backgroundColor: RENKLER.yumusak, borderRadius: 12, padding: 12, textAlign: 'center' as const },
};
