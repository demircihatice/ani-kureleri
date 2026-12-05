import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Image, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Redirect, router } from 'expo-router';
import { usePreventRemove } from 'expo-router/react-navigation';
import Ionicons from '@expo/vector-icons/Ionicons';
import * as Picker from 'expo-image-picker';
import { randomUUID } from 'expo-crypto';
import { Directory, File, Paths } from 'expo-file-system';
import { duyguSunumu, type DuyguKodu } from '../../constants/duyguSunumu';
import { EDGE_CHOICES, edgeFeedback, rankedAppEmotions, type EdgeAnalysis } from '../../lib/edgeAnalysis';
import { photoEmotionTarget } from '../../lib/edgePresentation';
import { connectSphere, nativeSphere, type SphereCommand, type SphereStatus } from '../../services/edgeSphere';
import { edgeModelsInstalled, importEdgeModels, localPhotoAnalysisAvailable, runEdgePhoto } from '../../services/edgeRuntime';
import { useOturum } from '../../hooks/useOturum';
import { yerelAniKaydet } from '../../services/localMemoryService';

const C = {
  bg: '#F8F7FB', ink: '#272339', muted: '#615975', primary: '#514477',
  border: '#E3DEEA', lilac: '#EAE4F7', white: '#FFFFFF', green: '#377559',
};
const tints: Record<DuyguKodu, string> = {
  anger: '#F9E3E5', shame: '#FAE8DB', joy: '#FFF1CC', disgust: '#E4F0E2',
  sadness: '#DFEBFA', surprise: '#EAE5FA', fear: '#F2E4F3', alexithymia: '#EDECF1',
};

function Button({ label, onPress, disabled, secondary, icon }: {
  label: string; onPress: () => void; disabled?: boolean; secondary?: boolean;
  icon?: keyof typeof Ionicons.glyphMap;
}) {
  return <Pressable accessibilityRole="button" accessibilityState={{ disabled }} disabled={disabled} onPress={onPress}
    style={({ pressed }) => [s.button, secondary && s.secondary, (pressed || disabled) && { opacity: .62 }]}>
    {icon && <Ionicons name={icon} size={20} color={secondary ? C.primary : C.white} />}
    <Text style={[s.buttonLabel, secondary && { color: C.primary }]}>{label}</Text>
  </Pressable>;
}

function EmotionCard({ value, selected, pick, compact }: {
  value: DuyguKodu; selected: boolean; pick: (value: DuyguKodu) => void; compact?: boolean;
}) {
  const emotion = duyguSunumu(value)!;
  return <Pressable accessibilityRole="radio" accessibilityState={{ checked: selected }}
    onPress={() => pick(value)}
    style={[s.emotion, compact && s.compact, { backgroundColor: tints[value] }, selected && s.selected]}>
    <Text style={s.emoji}>{emotion.ikon}</Text>
    <Text style={s.emotionLabel}>{emotion.ad}</Text>
    {selected && <Ionicons name="checkmark-circle" size={19} color={C.primary} />}
  </Pressable>;
}

export default function EdgeAiScreen() {
  if (Platform.OS !== 'android') return <Redirect href="/" />;
  return <PhotoExperience />;
}

function PhotoExperience() {
  const { oturum } = useOturum();
  return <MemoryAnalysis key={oturum?.user.id} userId={oturum?.user.id ?? ''} />;
}

function MemoryAnalysis({ userId }: { userId: string }) {
  const [available] = useState(localPhotoAnalysisAvailable);
  const [installed, setInstalled] = useState(() => available && edgeModelsInstalled());
  const [stage, setStage] = useState<'home' | 'analyzing' | 'result' | 'success'>('home');
  const [photo, setPhoto] = useState<{ uri: string; width: number; height: number }>();
  const [result, setResult] = useState<EdgeAnalysis>();
  const [targetId, setTargetId] = useState<string>();
  const [emotion, setEmotion] = useState<DuyguKodu>();
  const [analysisId, setAnalysisId] = useState<string>();
  const [showAll, setShowAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  usePreventRemove(saving, () => {});
  const [error, setError] = useState('');
  const [sphereMessage, setSphereMessage] = useState('');
  const [connection, setConnection] = useState<SphereStatus>('idle');
  const sphere = useRef<ReturnType<typeof nativeSphere>>(null);
  const unfinishedLight = useRef(false);
  const requested = useRef(false);
  const confirmed = useRef(false);
  const revision = useRef(0);
  const scroll = useRef<ScrollView>(null);
  const target = result?.targets.find(item => item.id === targetId);
  const people = result?.targets.filter(item => item.box && item.personId !== undefined)
    .sort((a, b) => (a.box![0] + a.box![2]) - (b.box![0] + b.box![2])
      || (a.box![1] + a.box![3]) - (b.box![1] + b.box![3])) ?? [];
  const suggestions = target ? rankedAppEmotions(target.prediction) : [];
  const selectedEmotion = duyguSunumu(emotion);
  function pickEmotion(value: DuyguKodu) {
    if (!requested.current) setEmotion(value);
  }
  function selectTarget(item: EdgeAnalysis['targets'][number]) {
    setTargetId(item.id);
    setEmotion(rankedAppEmotions(item.prediction)[0]);
    setShowAll(false);
  }

  useEffect(() => {
    if (!available) return;
    const module = nativeSphere();
    sphere.current = module;
    const sub = module?.addListener('onStatus', ({ state }) => setConnection(state));
    void module?.status().then(value => { if (sphere.current === module) setConnection(value); }).catch(console.warn);
    return () => {
      revision.current++;
      if (unfinishedLight.current) void module?.send('off').catch(console.warn);
      sub?.remove();
      sphere.current = null;
    };
  }, [available]);

  useEffect(() => { scroll.current?.scrollTo({ y: 0, animated: false }); }, [stage]);

  async function send(command: SphereCommand) {
    try { return await sphere.current?.send(command) ?? false; }
    catch (problem) {
      console.warn('Küre komutu', command, problem);
      setSphereMessage('Küreye ulaşılamadı.');
      return false;
    }
  }

  async function connect() {
    if (!available || connection !== 'idle') return;
    if (!sphere.current) {
      setSphereMessage('Küre bağlantısı bu sürümde kullanılamıyor.');
      return;
    }
    setSphereMessage('');
    setConnection('connecting');
    try {
      await connectSphere(sphere.current);
      if (unfinishedLight.current) void send('analyzing');
    }
    catch (problem) {
      console.warn('Küre bağlantısı', problem);
      setConnection('idle');
      setSphereMessage('Küreye bağlanılamadı. Bluetooth’u ve kürenin açık olduğunu kontrol et.');
    }
  }

  function reset() {
    revision.current++;
    if (unfinishedLight.current) void send('off');
    unfinishedLight.current = false;
    confirmed.current = false;
    setPhoto(undefined);
    setEmotion(undefined);
    setResult(undefined);
    setTargetId(undefined);
    setError('');
    setShowAll(false);
    setStage('home');
  }

  async function analyze() {
    if (!installed || requested.current) return;
    requested.current = true;
    const request = ++revision.current;
    setBusy(true);
    setError('');
    try {
      const picked = await Picker.launchImageLibraryAsync({ mediaTypes: ['images'], allowsEditing: false });
      if (picked.canceled || request !== revision.current) return;
      const asset = picked.assets[0];
      if ((asset.fileSize ?? 0) > 10 * 1024 * 1024) {
        setError('10 MB veya daha küçük bir fotoğraf seç.');
        return;
      }
      setPhoto(asset);
      setStage('analyzing');
      unfinishedLight.current = true;
      void send('analyzing');
      const analysis = await runEdgePhoto(asset.uri);
      if (request !== revision.current) return;
      const selected = photoEmotionTarget(analysis.targets);
      if (!selected) throw new Error('Fotoğraf için analiz sonucu bulunamadı.');
      const id = randomUUID();
      try { writeLocal('edge-analysis-a32-2', id, analysis); }
      catch (problem) { console.warn('Analiz kaydı', problem); }
      setResult(analysis);
      setAnalysisId(id);
      selectTarget(selected);
      setStage('result');
    } catch (problem) {
      if (request !== revision.current) return;
      console.warn('Fotoğraf analizi', problem);
      reset();
      setError('Fotoğraf analiz edilemedi. Yeniden dene.');
    } finally {
      requested.current = false;
      setBusy(false);
    }
  }

  async function confirm() {
    if (!result || !photo || !analysisId || !target || !emotion || requested.current || confirmed.current) return;
    requested.current = true;
    setSaving(true);
    setError('');
    try {
      const feedback = edgeFeedback(result, analysisId, target.id, emotion);
      await yerelAniKaydet(userId, analysisId, photo, emotion);
      try { writeLocal('edge-feedback-a32-2', randomUUID(), feedback); }
      catch (problem) { console.warn('Geri bildirim kaydı', problem); }
      confirmed.current = true;
      unfinishedLight.current = false;
      void send(emotion);
      setStage('success');
    } catch (problem) {
      console.warn('Duygu kaydı', problem);
      if (unfinishedLight.current) void send('off');
      unfinishedLight.current = false;
      setError('Anı Galeri’ye kaydedilemedi. Yeniden dene.');
    } finally {
      requested.current = false;
      setSaving(false);
    }
  }

  async function setup() {
    setBusy(true);
    setError('');
    try { await importEdgeModels(); setInstalled(true); }
    catch (problem) { console.warn('Fotoğraf analizi kurulumu', problem); setError('Kurulum tamamlanamadı. Klasörü kontrol et.'); }
    finally { setBusy(false); }
  }

  const photoRatio = photo && photo.width > 0 && photo.height > 0 ? photo.width / photo.height : 4 / 3;
  const photoWidth = Math.min(200, 155 * Math.max(.01, photoRatio));
  const sphereLabel = connection === 'connected' ? 'Küre bağlı'
    : connection === 'connecting' ? 'Bağlanıyor…' : 'Küreye bağlan';
  function exit() {
    if (requested.current && stage === 'result') return;
    if (stage !== 'home') reset();
    else if (router.canGoBack()) router.back();
    else router.replace('/galeri');
  }
  return <SafeAreaView style={s.screen}>
    <View style={s.header}>
      <Pressable accessibilityRole="button" accessibilityLabel="Geri" onPress={exit} style={s.brand}>
        <Ionicons name="ellipse" size={19} color={C.primary} />
        <Text style={s.brandText}>Anı Küresi</Text>
      </Pressable>
      <Pressable accessibilityRole="button" accessibilityState={{ disabled: !available || connection !== 'idle' }}
        disabled={!available || connection !== 'idle'} onPress={() => void connect()} style={s.status}>
        <View style={[s.dot, connection === 'connected' && { backgroundColor: C.green }]} />
        <Text style={s.statusText}>{sphereLabel}</Text>
      </Pressable>
    </View>
    <ScrollView ref={scroll} contentContainerStyle={[s.content, stage !== 'result' && s.centerContent]}>
      {!!sphereMessage && <Text accessibilityLiveRegion="polite" style={s.message}>{sphereMessage}</Text>}
      {!available ? <View style={s.panel}>
        <Text accessibilityRole="header" style={s.title}>Fotoğraf analizi</Text>
        <Text style={s.message}>Fotoğraf analizi için Anı Küresi’nin Android uygulamasını aç.</Text>
      </View> : !installed ? <View style={s.panel}>
        <Text accessibilityRole="header" style={s.title}>İlk kurulum</Text>
        <Button label="Kurulum klasörünü seç" disabled={busy} onPress={() => void setup()} />
      </View> : stage === 'home' ? <View style={s.hero}>
        <View style={s.orbHalo}><View style={s.orb}><View style={s.shine} /><View style={s.orbShade} /></View></View>
        <Text accessibilityRole="header" style={s.title}>Bir anı seç</Text>
        <Button label="Fotoğraf seç" icon="image-outline" disabled={busy} onPress={() => void analyze()} />
        <Button label="Galeriye dön" icon="grid-outline" secondary onPress={() => router.replace('/galeri')} />
      </View> : stage === 'analyzing' ? <View style={s.hero}>
        <ActivityIndicator color={C.primary} size="large" />
        <Text accessibilityRole="header" accessibilityLiveRegion="polite" style={s.title}>Anınız analiz ediliyor...</Text>
        <Button label="Vazgeç" secondary onPress={reset} />
      </View> : stage === 'result' ? <>
        {photo ? <Image accessibilityLabel="Seçilen fotoğraf" source={{ uri: photo.uri }} resizeMode="contain"
          style={[s.photo, { width: photoWidth, aspectRatio: Math.max(.01, photoRatio) }]} />
          : <View style={[s.photo, s.placeholder]}><Ionicons name="image-outline" size={36} color={C.primary} /></View>}
        <Text style={s.kicker}>Analiz tamamlandı</Text>
        <Text accessibilityRole="header" style={s.title}>Bu anının duygusu ne?</Text>
        {target && <View style={s.section}>
          {people.length > 1 && <View accessibilityRole="radiogroup" accessibilityLabel="Fotoğraftaki kişiler" style={s.chips}>
            {people.map((item, index) => <Pressable key={item.id} accessibilityRole="radio"
              accessibilityLabel={`Soldan ${index + 1}. kişi`}
              accessibilityState={{ checked: item.id === target.id }} disabled={saving}
              onPress={() => selectTarget(item)}
              style={[s.emotion, s.compact, item.id === target.id && s.selected]}>
              <Text style={s.buttonLabelDark}>Kişi {index + 1}</Text>
            </Pressable>)}
          </View>}
          {suggestions.length > 0 && <View accessibilityRole="radiogroup" style={s.cards}>
            {suggestions.map(value => <EmotionCard key={value} value={value} selected={emotion === value} pick={pickEmotion} />)}
          </View>}
          <Pressable accessibilityRole="button" accessibilityState={{ expanded: showAll }}
            onPress={() => setShowAll(!showAll)} style={s.link}>
            <Text style={s.buttonLabelDark}>Başka bir duygu seç</Text>
            <Ionicons name={showAll ? 'chevron-up' : 'chevron-down'} size={18} color={C.primary} />
          </Pressable>
          {showAll && <View accessibilityRole="radiogroup" style={s.chips}>
            {EDGE_CHOICES.filter(({ emotion: value }) => value !== 'alexithymia' && !suggestions.includes(value))
              .map(({ emotion: value }) => <EmotionCard key={value} value={value} selected={emotion === value} pick={pickEmotion} compact />)}
          </View>}
          <Pressable accessibilityRole="radio" accessibilityState={{ checked: emotion === 'alexithymia' }}
            onPress={() => pickEmotion('alexithymia')} style={[s.uncertain, emotion === 'alexithymia' && s.selected]}>
            <Ionicons name={emotion === 'alexithymia' ? 'radio-button-on' : 'radio-button-off'} size={20} color={C.primary} />
            <Text style={s.buttonLabelDark}>Duygumu belirleyemiyorum</Text>
          </Pressable>
        </View>}
      </> : selectedEmotion && <View style={s.hero}>
        <View style={[s.successOrb, { backgroundColor: tints[selectedEmotion.kod] }]}>
          <View style={[s.swatch, { backgroundColor: selectedEmotion.zemin }]} />
        </View>
        <Text accessibilityRole="header" style={s.title}>Duygun kaydedildi</Text>
        <Text style={s.successEmotion}>{selectedEmotion.ikon} {selectedEmotion.ad}</Text>
        <Button label="Galeri" icon="grid-outline" onPress={() => router.replace('/galeri')} />
      </View>}
      {!!error && <Text accessibilityRole="alert" style={s.message}>{error}</Text>}
    </ScrollView>
    {stage === 'result' && <View style={s.footer}>
      <Button label={saving ? 'Kaydediliyor…' : 'Duyguyu onayla'} icon="checkmark" disabled={!emotion || saving} onPress={() => void confirm()} />
    </View>}
  </SafeAreaView>;
}

function writeLocal(kind: string, id: string, data: unknown) {
  const directory = new Directory(Paths.document, kind);
  directory.create({ idempotent: true, intermediates: true });
  const file = new File(directory, id + '.json');
  file.create();
  file.write(JSON.stringify(data));
}

const s = StyleSheet.create({
  screen: { flex: 1, backgroundColor: C.bg },
  header: { width: '100%', maxWidth: 560, alignSelf: 'center', flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingHorizontal: 20, paddingVertical: 10, gap: 8 },
  brand: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, flexShrink: 1 },
  brandText: { color: C.ink, fontSize: 18, fontWeight: '800' },
  status: { minHeight: 40, borderRadius: 24, paddingHorizontal: 12, borderWidth: 1, borderColor: C.border, backgroundColor: C.white, flexDirection: 'row', alignItems: 'center', gap: 6 },
  statusText: { color: C.primary, fontSize: 13, fontWeight: '700' },
  dot: { width: 7, height: 7, borderRadius: 4, backgroundColor: '#A69BB7' },
  content: { width: '100%', maxWidth: 520, alignSelf: 'center', paddingHorizontal: 22, paddingTop: 12, paddingBottom: 22, gap: 16 },
  centerContent: { flexGrow: 1, justifyContent: 'center' },
  hero: { alignItems: 'stretch', gap: 18, paddingVertical: 16 },
  panel: { gap: 20, paddingVertical: 16 },
  title: { color: C.ink, textAlign: 'center', fontSize: 29, letterSpacing: -.8, fontWeight: '800' },
  kicker: { textAlign: 'center', fontSize: 13, fontWeight: '700', color: C.primary },
  button: { minHeight: 54, justifyContent: 'center', alignItems: 'center', flexDirection: 'row', gap: 8, backgroundColor: C.primary, borderRadius: 18, paddingHorizontal: 14, paddingVertical: 12 },
  secondary: { backgroundColor: C.white, borderWidth: 1, borderColor: C.border },
  buttonLabel: { color: C.white, fontSize: 16, fontWeight: '700', textAlign: 'center', flexShrink: 1 },
  buttonLabelDark: { color: C.primary, fontSize: 15, fontWeight: '700', flexShrink: 1 },
  orbHalo: { alignSelf: 'center', width: 164, height: 164, borderRadius: 82, overflow: 'hidden', backgroundColor: '#F0EAF9', justifyContent: 'center', alignItems: 'center', marginBottom: 8 },
  orb: { width: 126, height: 126, borderRadius: 63, overflow: 'hidden', backgroundColor: '#DCD2F1', borderWidth: 2, borderColor: '#EEE8FA' },
  shine: { position: 'absolute', width: 58, height: 58, borderRadius: 29, top: 13, left: 15, backgroundColor: '#ECE5F8' },
  orbShade: { position: 'absolute', left: -10, right: -10, bottom: -66, height: 128, borderRadius: 80, backgroundColor: '#BFB3E1' },
  photo: { width: 200, maxWidth: '100%', maxHeight: 155, alignSelf: 'center', borderRadius: 18, backgroundColor: C.lilac },
  placeholder: { height: 100, justifyContent: 'center', alignItems: 'center' },
  section: { gap: 9 },
  cards: { flexDirection: 'row', gap: 10 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  emotion: { flex: 1, minHeight: 91, justifyContent: 'center', alignItems: 'center', padding: 10, gap: 4, borderRadius: 17, borderWidth: 2, borderColor: 'transparent' },
  compact: { flex: 0, minHeight: 44, flexDirection: 'row', padding: 9 },
  emotionLabel: { color: C.ink, fontSize: 15, fontWeight: '700', textAlign: 'center' },
  emoji: { fontSize: 21 },
  selected: { borderColor: C.primary },
  link: { minHeight: 44, flexDirection: 'row', gap: 6, alignItems: 'center', justifyContent: 'center' },
  uncertain: { minHeight: 48, borderRadius: 14, borderWidth: 2, borderColor: C.border, backgroundColor: C.white, alignItems: 'center', flexDirection: 'row', paddingHorizontal: 12, gap: 8 },
  footer: { width: '100%', maxWidth: 520, alignSelf: 'center', paddingHorizontal: 22, paddingTop: 8, paddingBottom: 10 },
  message: { color: '#81364A', backgroundColor: '#FAEAF0', padding: 12, borderRadius: 12, textAlign: 'center' },
  successOrb: { alignSelf: 'center', width: 106, height: 106, borderRadius: 53, alignItems: 'center', justifyContent: 'center' },
  swatch: { width: 63, height: 63, borderRadius: 32, borderWidth: 3, borderColor: C.white },
  successEmotion: { textAlign: 'center', color: C.primary, fontSize: 20, fontWeight: '700' },
});
