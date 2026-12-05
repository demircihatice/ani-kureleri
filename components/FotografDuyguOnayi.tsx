import { useEffect, useRef, useState } from 'react';
import { Image, Platform, Text, View } from 'react-native';
import { Dugme } from './Dugme';
import { duyguSunumu, MODEL_DUYGULARI, type ModelDuyguKodu } from '../constants/duyguSunumu';
import { ORTAK } from '../constants/tema';
import { ApiHatasi, apiIstegi } from '../services/apiClient';
import { fotografiHazirla, kisiKirpimiSec } from '../services/photoService';
import type { SecilenFotograf } from '../types/ani';

type Tahmin = { emotion: ModelDuyguKodu; confidence: number; model_version: 'A22' };
type Kayit = { prediction: Tahmin; corrected_emotion: ModelDuyguKodu | null };

export function FotografDuyguOnayi({ id, fotograf, sira, onaylananDuyguyuGonder }: {
  id: string;
  fotograf?: string;
  sira: number;
  onaylananDuyguyuGonder?: (komut: Uppercase<ModelDuyguKodu>) => Promise<void>;
}) {
  const [kayit, kaydiAyarla] = useState<Kayit | null>(null);
  const [kirpim, kirpimiAyarla] = useState<SecilenFotograf | null>(null);
  const [secim, secimiAyarla] = useState<ModelDuyguKodu | null>(null);
  const [mesaj, mesajiAyarla] = useState('');
  const [mesgul, mesguluAyarla] = useState(false);
  const etkin = useRef<AbortController | null>(null);
  useEffect(() => () => etkin.current?.abort(), []);
  const yol = `/v1/images/${encodeURIComponent(id)}/prediction`;

  async function islem(yap: (sinyal: AbortSignal) => Promise<void>) {
    if (etkin.current) return;
    const kontrol = new AbortController();
    etkin.current = kontrol;
    mesguluAyarla(true);
    mesajiAyarla('');
    try { await yap(kontrol.signal); }
    catch {
      if (!kontrol.signal.aborted) mesajiAyarla('İşlem tamamlanamadı. Fotoğrafı ve API bağlantısını kontrol et.');
    } finally {
      etkin.current = null;
      if (!kontrol.signal.aborted) mesguluAyarla(false);
    }
  }

  function goster(veri: Kayit) {
    kaydiAyarla(veri);
    secimiAyarla(veri.corrected_emotion ?? veri.prediction.emotion);
  }

  async function sec(sinyal: AbortSignal) {
    try { goster(await apiIstegi<Kayit>(yol, { sinyal })); return; }
    catch (hata) {
      if (!(hata instanceof ApiHatasi) || hata.durum !== 404) throw hata;
    }
    if (sinyal.aborted) return;
    const sonuc = await kisiKirpimiSec();
    if (sonuc && !sinyal.aborted) kirpimiAyarla(sonuc);
  }

  async function analizEt(sinyal: AbortSignal) {
    if (!kirpim) return;
    const kisiKirpimi = await fotografiHazirla(kirpim);
    if (sinyal.aborted) return;
    try {
      const prediction = await apiIstegi<Tahmin>(yol, { yontem: 'POST', kisiKirpimi, sinyal });
      goster({ prediction, corrected_emotion: null });
    } catch (hata) {
      if (!(hata instanceof ApiHatasi) || hata.durum !== 409) throw hata;
      goster(await apiIstegi<Kayit>(yol, { sinyal }));
    }
    kirpimiAyarla(null);
  }

  async function onayla(sinyal: AbortSignal) {
    if (!kayit || !secim) return;
    if (kayit.corrected_emotion !== secim) {
      await apiIstegi(`${yol}-feedback`, { yontem: 'POST', govde: { emotion: secim }, sinyal });
      if (sinyal.aborted) return;
      kaydiAyarla({ ...kayit, corrected_emotion: secim });
    }
    if (onaylananDuyguyuGonder) {
      await onaylananDuyguyuGonder(secim.toUpperCase() as Uppercase<ModelDuyguKodu>);
    }
    if (!sinyal.aborted) mesajiAyarla('Duygu onaylandı.');
  }

  if (Platform.OS === 'web') return null;
  return <View style={{ gap: 10 }}>
    <Text style={ORTAK.etiket}>Fotoğraf {sira}</Text>
    {!!fotograf && <Image source={{ uri: fotograf }} style={{ width: 96, height: 96, borderRadius: 12 }} />}
    {!kayit && !kirpim && <Dugme baslik="Kişiyi seç ve kırp" ikincil bekliyor={mesgul} tiklaninca={() => void islem(sec)} />}
    {!!kirpim && <>
      <Image source={{ uri: kirpim.uri }} resizeMode="contain" style={{ width: 150, height: 150 }} />
      <Text style={ORTAK.metin}>Yalnız bu fotoğraftaki ilgili kişiyi içeren kırpımı gönder.</Text>
      <Dugme baslik="Kişi kırpımını analiz et" bekliyor={mesgul} tiklaninca={() => void islem(analizEt)} />
      <Dugme baslik="Kırpımı değiştir" ikincil devreDisi={mesgul} tiklaninca={() => void islem(sec)} />
    </>}
    {!!kayit && <>
      <Text style={ORTAK.metin}>İlk tahmin: {duyguSunumu(kayit.prediction.emotion)?.ad} · Güven %{(kayit.prediction.confidence * 100).toFixed(2)}</Text>
      {kayit.prediction.confidence < 0.60 && <Text accessibilityRole="alert" style={ORTAK.etiket}>Tahmin belirsiz</Text>}
      <Text style={ORTAK.metin}>Onaylayacağın duyguyu seç.</Text>
      {MODEL_DUYGULARI.map(duygu => <Dugme key={duygu.kod} ikincil={secim !== duygu.kod}
        baslik={duygu.ad} devreDisi={mesgul} tiklaninca={() => secimiAyarla(duygu.kod)} />)}
      <Dugme baslik="Duyguyu onayla" bekliyor={mesgul} tiklaninca={() => void islem(onayla)} />
    </>}
    {!!mesaj && <Text accessibilityLiveRegion="polite" style={ORTAK.metin}>{mesaj}</Text>}
  </View>;
}
