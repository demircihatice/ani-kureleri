import { useCallback, useEffect, useRef, useState } from 'react';
import { galleryLight } from '../../services/galleryLight';
import { AccessibilityInfo, ActivityIndicator, Animated, Easing, Image, Platform, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Redirect, router, useFocusEffect } from 'expo-router';
import { usePreventRemove } from 'expo-router/react-navigation';
import Ionicons from '@expo/vector-icons/Ionicons';
import * as Picker from 'expo-image-picker';
import { randomUUID } from 'expo-crypto';
import { Directory, File, Paths } from 'expo-file-system';
import { duyguSunumu, type DuyguKodu } from '../../constants/duyguSunumu';
import { EDGE_CHOICES, edgeFeedback, initialEmotion, rankedAppEmotions, type EdgeAnalysis } from '../../lib/edgeAnalysis';
import { photoEmotionTarget } from '../../lib/edgePresentation';
import { connectSphere, nativeSphere, subscribeSphereStatus, type SphereCommand, type SphereStatus } from '../../services/edgeSphere';
import { edgeModelsInstalled, installBundledModels, localPhotoAnalysisAvailable, runEdgePhoto } from '../../services/edgeRuntime';
import { useOturum } from '../../hooks/useOturum';
import { yerelAniKaydet } from '../../services/localMemoryService';
import { DuyguDairesi } from '../../components/ui/DuyguDairesi';
import { DuyguKarakteri } from '../../components/ui/DuyguKarakteri';
import { DUYGU_ANIMASYONLARI, DUYGU_BASARI_YERLESIMLERI } from '../../components/ui/duyguAnimasyonlari';
import { RENKLER } from '../../constants/tema';

const C = {
  bg: RENKLER.zemin, ink: RENKLER.yazi, muted: RENKLER.ikincil, primary: RENKLER.anaKoyu,
  border: RENKLER.kenar, lilac: RENKLER.yumusak, white: RENKLER.yuzey, green: RENKLER.ana,
};
function Button({ label, onPress, disabled, secondary, icon, compact, success }: {
  label: string; onPress: () => void; disabled?: boolean; secondary?: boolean;
  icon?: keyof typeof Ionicons.glyphMap; compact?: boolean; success?: boolean;
}) {
  return <Pressable accessibilityRole="button" accessibilityState={{ disabled }} disabled={disabled} onPress={onPress}
    style={({ pressed }) => [s.button, secondary && s.secondary, compact && s.compactButton, success && s.successGalleryButton, (pressed || disabled) && { opacity: .62 }]}>
    {icon && <Ionicons name={icon} size={20} color={secondary ? C.primary : C.white} />}
    <Text style={[s.buttonLabel, secondary && { color: C.primary }]}>{label}</Text>
  </Pressable>;
}

function EmotionCard({ value, selected, pick, compact }: {
  value: DuyguKodu; selected: boolean; pick: (value: DuyguKodu) => void; compact?: boolean; rank?: number;
}) {
  return <DuyguDairesi kod={value} secili={selected} onPress={() => pick(value)} boyut={compact ? 68 : 82} />;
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
  const [installing, setInstalling] = useState(() => available && !edgeModelsInstalled());
  const [stage, setStage] = useState<'home' | 'analyzing' | 'result' | 'success'>('home');
  const [photo, setPhoto] = useState<{ uri: string; width: number; height: number }>();
  const [result, setResult] = useState<EdgeAnalysis>();
  const [targetId, setTargetId] = useState<string>();
  // Çok kişili fotoğraflarda seçimler kişi kimliğine göre ayrı tutulur.
  const [personSelections, setPersonSelections] = useState<Record<string, DuyguKodu>>({});
  const [analysisId, setAnalysisId] = useState<string>();
  const [showAll, setShowAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  usePreventRemove(saving, () => {});
  useFocusEffect(useCallback(() => galleryLight.hold(), []));
  const releaseAnalysis = useRef<(() => void) | undefined>(undefined);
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
  const emotion = target ? personSelections[target.id] ?? initialEmotion(target.prediction) : undefined;
  const selectedEmotion = duyguSunumu(emotion);
  const { width: windowWidth } = useWindowDimensions();
  const successScale = Math.min(1, Math.max(.72, (windowWidth - 44) / 380));
  const successAnimation = useRef({
    character: new Animated.Value(0), motion: new Animated.Value(0),
    emotionName: new Animated.Value(0), content: new Animated.Value(0),
  }).current;
  const [reduceMotion, setReduceMotion] = useState(false);

  useEffect(() => {
    let active = true;
    void AccessibilityInfo.isReduceMotionEnabled().then(value => { if (active) setReduceMotion(value); });
    const subscription = AccessibilityInfo.addEventListener('reduceMotionChanged', setReduceMotion);
    return () => { active = false; subscription.remove(); };
  }, []);

  useEffect(() => {
    const values = Object.values(successAnimation);
    values.forEach(value => value.stopAnimation());
    values.forEach(value => value.setValue(0));
    if (stage !== 'success' || !selectedEmotion) return;
    if (reduceMotion) {
      values.forEach(value => value.setValue(1));
      return;
    }
    const enter = Animated.parallel([
      Animated.sequence([Animated.delay(55), Animated.spring(successAnimation.character, { toValue: 1, speed: 16, bounciness: 7, useNativeDriver: true })]),
      Animated.sequence([Animated.delay(220), Animated.timing(successAnimation.motion, { toValue: 1, duration: 760, easing: Easing.inOut(Easing.cubic), useNativeDriver: true })]),
      Animated.sequence([Animated.delay(430), Animated.timing(successAnimation.emotionName, { toValue: 1, duration: 260, easing: Easing.out(Easing.quad), useNativeDriver: true })]),
      Animated.sequence([Animated.delay(610), Animated.timing(successAnimation.content, { toValue: 1, duration: 300, easing: Easing.out(Easing.quad), useNativeDriver: true })]),
    ], { stopTogether: false });
    enter.start();
    return () => enter.stop();
  }, [stage, selectedEmotion?.kod, reduceMotion, successAnimation]);

  const successLayout = selectedEmotion ? DUYGU_BASARI_YERLESIMLERI[selectedEmotion.kod] : undefined;
  const successEmotionName = selectedEmotion?.ad.toLocaleUpperCase('tr-TR');
  const characterMotion = selectedEmotion ? emotionMotion(selectedEmotion.kod, successAnimation.motion) : undefined;
  const characterEntrance = {
    opacity: successAnimation.character,
    transform: [{ translateY: successAnimation.character.interpolate({ inputRange: [0, 1], outputRange: [14, 0] }) },
      { scale: successAnimation.character.interpolate({ inputRange: [0, 1], outputRange: [.84, 1] }) },
      ...(characterMotion?.transform ?? [])],
  };

  useEffect(() => {
    if (!available || installed) return;
    let active = true;
    setInstalling(true);
    setError('');
    void installBundledModels().then(() => {
      if (!active) return;
      setInstalled(true);
    }).catch(problem => {
      if (!active) return;
      console.warn('Gömülü model kurulumu', problem);
      setError('Fotoğraf analizi için gerekli modeller kurulamadı. Yeniden dene.');
    }).finally(() => {
      if (active) setInstalling(false);
    });
    return () => { active = false; };
  }, [available, installed]);
  function pickEmotion(value: DuyguKodu) {
    if (!requested.current) {
      if (targetId) setPersonSelections(previous => ({ ...previous, [targetId]: value }));
    }
  }
  function selectTarget(item: EdgeAnalysis['targets'][number]) {
    if (requested.current || confirmed.current) return;
    setTargetId(item.id);
    setShowAll(false);
  }

  useEffect(() => {
    if (!available) return;
    // Use the shared status store so this screen and Profil never diverge.
    if (typeof subscribeSphereStatus === 'function') {
      const unsubscribe = subscribeSphereStatus(setConnection);
      sphere.current = nativeSphere();
      return () => {
        revision.current++;
        if (unfinishedLight.current) void sphere.current?.send('off').catch(console.warn);
        releaseAnalysis.current?.();
        unsubscribe();
        sphere.current = null;
      };
    }
    const module = nativeSphere();
    sphere.current = module;
    const sub = module?.addListener('onStatus', ({ state }) => setConnection(state));
    void module?.status().then(value => { if (sphere.current === module) setConnection(value); }).catch(console.warn);
    return () => {
      revision.current++;
      if (unfinishedLight.current) void module?.send('off').catch(console.warn);
      releaseAnalysis.current?.();
      sub?.remove();
      sphere.current = null;
    };
  }, [available]);

  useEffect(() => { scroll.current?.scrollTo({ y: 0, animated: false }); }, [stage]);

  async function send(command: SphereCommand) {
    if (command === 'analyzing') releaseAnalysis.current ??= galleryLight.hold();
    const release = command === 'analyzing' ? undefined : releaseAnalysis.current ?? galleryLight.hold();
    if (release) releaseAnalysis.current = undefined;
    try {
      const sent = await sphere.current?.send(command) ?? false;
      // Match EdgeSphereModule's existing ten-second confirmed emotion.
      if (sent && command !== 'off' && command !== 'analyzing') galleryLight.protectConfirmation();
      release?.();
      return sent;
    }
    catch (problem) {
      release?.();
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
    setPersonSelections({});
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
      setResult(analysis);
      setAnalysisId(id);
      setPersonSelections({});
      setTargetId(selected.id);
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
    if (target.prediction.decision.uncertain && personSelections[target.id] !== emotion) return;
    requested.current = true;
    const releaseSave = galleryLight.hold();
    setSaving(true);
    setError('');
    try {
      const feedback = edgeFeedback(result, analysisId, target.id, emotion);
      await yerelAniKaydet(userId, analysisId, photo, emotion);
      try { writeLocal('edge-analysis-a32-2', analysisId, result); }
      catch (problem) { console.warn('Analiz kaydı', problem); }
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
      releaseSave();
      setSaving(false);
    }
  }

  async function setup() {
    setBusy(true);
    setError('');
    setInstalling(true);
    try { await installBundledModels(); setInstalled(true); }
    catch (problem) { console.warn('Fotoğraf analizi kurulumu', problem); setError('Fotoğraf analizi için gerekli modeller kurulamadı. Yeniden dene.'); }
    finally { setInstalling(false); setBusy(false); }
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
        <ActivityIndicator color={C.primary} size="large" />
        <Text accessibilityRole="header" style={s.title}>{installing ? 'Fotoğraf analizi hazırlanıyor' : 'Kurulum tamamlanamadı'}</Text>
        <Text style={s.message}>{installing ? 'Gerekli modeller uygulamaya otomatik olarak kuruluyor…' : 'Yeniden deneyerek kurulumu tamamlayabilirsin.'}</Text>
        {!installing && <Button label="Yeniden dene" disabled={busy} onPress={() => void setup()} />}
      </View> : stage === 'home' ? <View style={s.hero}>
        <View style={s.orbHalo}><View style={s.orb}><View style={s.shine} /><View style={s.orbShade} /></View></View>
        <Text accessibilityRole="header" style={s.title}>Bir anı seç</Text>
        <Button label="Fotoğraf seç" icon="image-outline" disabled={busy} onPress={() => void analyze()} />
        <Button label="Galeriye dön" icon="grid-outline" secondary onPress={() => router.replace('/galeri')} />
      </View> : stage === 'analyzing' ? <View style={s.hero}>
        <ActivityIndicator color={C.primary} size="large" />
        <Text accessibilityRole="header" accessibilityLiveRegion="polite" style={s.title}>Anınız analiz ediliyor...</Text>
        <Button label="Vazgeç" compact secondary onPress={reset} />
      </View> : stage === 'result' ? <>
        {photo ? <Image accessibilityLabel="Seçilen fotoğraf" source={{ uri: photo.uri }} resizeMode="contain"
          style={[s.photo, { width: photoWidth, aspectRatio: Math.max(.01, photoRatio) }]} />
          : <View style={[s.photo, s.placeholder]}><Ionicons name="image-outline" size={36} color={C.primary} /></View>}
        <Text style={s.kicker}>{target?.prediction.decision.uncertain && !emotion ? 'Tahmin belirsiz. Duyguyu sen seç.' : 'Analiz tamamlandı'}</Text>
        <Text accessibilityRole="header" style={s.title}>Bu anının duygusu ne?</Text>
        {target && <View style={s.section}>
          {people.length > 1 && <View style={s.personPanel}>
            <Text style={s.sectionTitle}>Kimi değerlendirelim?</Text>
            <View accessibilityRole="radiogroup" accessibilityLabel="Fotoğraftaki kişiler" style={s.chips}>
            {people.map((item, index) => <Pressable key={item.id} accessibilityRole="radio"
              accessibilityLabel={`Soldan ${index + 1}. kişi`}
              accessibilityState={{ checked: item.id === target.id }} disabled={saving}
              onPress={() => selectTarget(item)}
              style={[s.emotion, s.compact, item.id === target.id && s.selected]}>
              <Ionicons name="person-outline" size={17} color={C.primary} />
              <Text style={s.buttonLabelDark}>{index + 1}. kişi</Text>
            </Pressable>)}
            </View>
          </View>}
          {suggestions.length > 0 && <View style={s.suggestionPanel}>
            <View accessibilityRole="radiogroup" style={s.cards}>
              {suggestions.map((value) => <EmotionCard key={value} value={value}
                selected={emotion === value} pick={pickEmotion} />)}
            </View>
          </View>}
          <Pressable accessibilityRole="button" accessibilityState={{ expanded: showAll }}
            onPress={() => setShowAll(!showAll)} style={s.moreButton}>
            <View style={s.moreIcon}><Ionicons name="ellipsis-horizontal" size={17} color={C.primary} /></View>
            <Text style={s.buttonLabelDark}>Diğer duygular</Text>
            <Ionicons name={showAll ? 'chevron-up' : 'chevron-down'} size={18} color={C.primary} />
          </Pressable>
          {showAll && <View accessibilityRole="radiogroup" style={s.allEmotions}>
            {EDGE_CHOICES.filter(({ emotion: value }) => value !== 'alexithymia' && !suggestions.includes(value))
              .map(({ emotion: value }) => <EmotionCard key={value} value={value} selected={emotion === value} pick={pickEmotion} compact />)}
          </View>}
          <Pressable accessibilityRole="radio" accessibilityState={{ checked: emotion === 'alexithymia' }}
            onPress={() => pickEmotion('alexithymia')} style={[s.uncertain, emotion === 'alexithymia' && s.selected]}>
            <Ionicons name={emotion === 'alexithymia' ? 'radio-button-on' : 'radio-button-off'} size={20} color={C.primary} />
            <View style={s.uncertainCopy}>
              <Text style={s.buttonLabelDark}>Henüz emin değilim</Text>
            </View>
          </Pressable>
        </View>}
      </> : selectedEmotion && successLayout && <View style={s.successHero}>
        <View style={[s.successArtboard, { height: 350 * successScale, marginTop: 24 * successScale }]}>
          <Animated.View style={[s.successCharacter, {
            top: successLayout.karakterTop * successScale,
            left: '50%',
            marginLeft: -(successLayout.karakterBoyut * successScale) / 2,
          }, characterEntrance]}>
            <DuyguKarakteri kod={selectedEmotion.kod} boyut={successLayout.karakterBoyut * successScale} />
          </Animated.View>
          <Animated.Text style={[s.successEmotion, {
            top: (successLayout.karakterTop + successLayout.karakterBoyut + 10) * successScale,
            color: selectedEmotion.zemin,
            opacity: successAnimation.emotionName,
            transform: [{ translateY: successAnimation.emotionName.interpolate({ inputRange: [0, 1], outputRange: [8, 0] }) }],
          }]}>{successEmotionName}</Animated.Text>
        </View>
        <Animated.View style={[s.successActions, { opacity: successAnimation.content, transform: [{ translateY: successAnimation.content.interpolate({ inputRange: [0, 1], outputRange: [8, 0] }) }] }]}>
          <Text accessibilityRole="header" style={[s.title, s.successTitle]}>Anın kaydedildi!</Text>
          <Button label="Galeri" icon="grid-outline" success onPress={() => router.replace('/galeri')} />
        </Animated.View>
      </View>}
      {!!error && <Text accessibilityRole="alert" style={s.message}>{error}</Text>}
    </ScrollView>
    {stage === 'result' && <View style={s.footer}>
      <Button label={saving ? 'Kaydediliyor…' : emotion ? 'Duyguyu onayla' : 'Önce bir duygu seç'} icon="checkmark" disabled={!emotion || saving} onPress={() => void confirm()} />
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
  successHero: { alignItems: 'stretch', gap: 4, paddingTop: 8, paddingBottom: 8 },
  successActions: { alignItems: 'stretch', gap: 24 },
  panel: { gap: 20, paddingVertical: 16 },
  title: { color: C.ink, textAlign: 'center', fontSize: 29, letterSpacing: -.8, fontWeight: '800' },
  successTitle: { fontSize: 23, letterSpacing: -.2 },
  successGalleryButton: { width: '70%', height: 48, minHeight: 48, alignSelf: 'center', paddingVertical: 0 },
  kicker: { textAlign: 'center', fontSize: 13, fontWeight: '700', color: C.primary },
  button: { minHeight: 54, justifyContent: 'center', alignItems: 'center', flexDirection: 'row', gap: 8, backgroundColor: C.primary, borderRadius: 18, paddingHorizontal: 14, paddingVertical: 12 },
  secondary: { backgroundColor: C.white, borderWidth: 1, borderColor: C.border },
  buttonLabel: { color: C.white, fontSize: 16, fontWeight: '700', textAlign: 'center', flexShrink: 1 },
  compactButton: { alignSelf: 'center', minWidth: 132, minHeight: 44, paddingHorizontal: 22 },
  buttonLabelDark: { color: C.primary, fontSize: 15, fontWeight: '700', flexShrink: 1 },
  orbHalo: { alignSelf: 'center', width: 164, height: 164, borderRadius: 82, overflow: 'hidden', backgroundColor: '#F1F1F1', justifyContent: 'center', alignItems: 'center', marginBottom: 8 },
  orb: { width: 126, height: 126, borderRadius: 63, overflow: 'hidden', backgroundColor: '#D9D9D9', borderWidth: 2, borderColor: '#F8F8F8' },
  shine: { position: 'absolute', width: 58, height: 58, borderRadius: 29, top: 13, left: 15, backgroundColor: '#EEEEEE' },
  orbShade: { position: 'absolute', left: -10, right: -10, bottom: -66, height: 128, borderRadius: 80, backgroundColor: '#B8B8B8' },
  photo: { width: 200, maxWidth: '100%', maxHeight: 155, alignSelf: 'center', borderRadius: 18, backgroundColor: C.lilac },
  placeholder: { height: 100, justifyContent: 'center', alignItems: 'center' },
  section: { gap: 12 },
  sectionTitle: { color: C.ink, fontSize: 17, fontWeight: '800' },
  personPanel: { gap: 8, padding: 14, borderRadius: 20, backgroundColor: C.white, borderWidth: 1, borderColor: C.border },
  suggestionPanel: { gap: 8, padding: 15, borderRadius: 22, backgroundColor: C.white, borderWidth: 1, borderColor: C.border },
  cards: { flexDirection: 'row', gap: 18, paddingTop: 3, justifyContent: 'center', flexWrap: 'wrap' },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  allEmotions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, padding: 12, borderRadius: 18, backgroundColor: C.white, borderWidth: 1, borderColor: C.border },
  emotion: { flex: 1, minHeight: 108, justifyContent: 'center', padding: 12, gap: 8, borderRadius: 18, borderWidth: 2, borderColor: 'transparent' },
  compact: { flex: 0, minHeight: 44, flexDirection: 'row', padding: 9 },
  emotionHeader: { width: '100%', flexDirection: 'row', alignItems: 'center', gap: 9 },
  emotionIcon: { width: 38, height: 38, borderRadius: 19, justifyContent: 'center', alignItems: 'center', backgroundColor: 'rgba(255,255,255,.62)' },
  emotionCopy: { flex: 1, gap: 1 },
  optionHint: { color: C.primary, fontSize: 11, fontWeight: '800', textTransform: 'uppercase', letterSpacing: .5 },
  cardHint: { color: C.muted, fontSize: 12, fontWeight: '600' },
  emotionLabel: { color: C.ink, fontSize: 15, fontWeight: '700', textAlign: 'center' },
  emotionLabelWide: { textAlign: 'left' },
  selected: { borderColor: C.primary },
  moreButton: { minHeight: 50, borderRadius: 16, backgroundColor: C.lilac, flexDirection: 'row', gap: 8, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 12 },
  moreIcon: { width: 25, height: 25, borderRadius: 13, backgroundColor: C.white, alignItems: 'center', justifyContent: 'center' },
  uncertain: { minHeight: 48, borderRadius: 14, borderWidth: 2, borderColor: C.border, backgroundColor: C.white, alignItems: 'center', flexDirection: 'row', paddingHorizontal: 12, gap: 8 },
  uncertainCopy: { flex: 1, gap: 2 },
  footer: { width: '100%', maxWidth: 520, alignSelf: 'center', paddingHorizontal: 22, paddingTop: 8, paddingBottom: 10 },
  message: { color: '#81364A', backgroundColor: '#FAEAF0', padding: 12, borderRadius: 12, textAlign: 'center' },
  successArtboard: { width: '100%', maxWidth: 380, alignSelf: 'center', position: 'relative', overflow: 'visible' },
  successCharacter: { position: 'absolute', zIndex: 1 },
  successEmotion: { position: 'absolute', left: 8, right: 8, textAlign: 'center', fontSize: 34, lineHeight: 40, fontWeight: '900' },
});

function emotionMotion(kod: DuyguKodu, value: Animated.Value) {
  const profile = DUYGU_ANIMASYONLARI[kod];
  switch (profile) {
    case 'salla': return { transform: [{ translateX: value.interpolate({ inputRange: [0, .25, .5, .75, 1], outputRange: [0, -4, 4, -2, 0] }) }, { rotate: value.interpolate({ inputRange: [0, .25, .5, .75, 1], outputRange: ['0deg', '-4deg', '4deg', '-2deg', '0deg'] }) }] };
    case 'cekingen': return { transform: [{ rotate: value.interpolate({ inputRange: [0, .5, 1], outputRange: ['0deg', '-5deg', '0deg'] }) }, { scale: value.interpolate({ inputRange: [0, .5, 1], outputRange: [1, .94, 1] }) }] };
    case 'zipla': return { transform: [{ translateY: value.interpolate({ inputRange: [0, .2, .4, .6, .8, 1], outputRange: [0, -8, 0, -7, 0, 0] }) }, { scaleX: value.interpolate({ inputRange: [0, .2, .4, .6, .8, 1], outputRange: [1, 1.04, .98, 1.04, .98, 1] }) }, { scaleY: value.interpolate({ inputRange: [0, .2, .4, .6, .8, 1], outputRange: [1, .97, 1.02, .97, 1.02, 1] }) }] };
    case 'geriCekil': return { transform: [{ translateX: value.interpolate({ inputRange: [0, .5, 1], outputRange: [0, -6, 0] }) }, { rotate: value.interpolate({ inputRange: [0, .5, 1], outputRange: ['0deg', '4deg', '0deg'] }) }] };
    case 'uzul': return { transform: [{ translateY: value.interpolate({ inputRange: [0, .55, 1], outputRange: [0, 6, 0] }) }, { scale: value.interpolate({ inputRange: [0, .55, 1], outputRange: [1, .96, 1] }) }] };
    case 'saskin': return { transform: [{ scale: value.interpolate({ inputRange: [0, .35, .65, 1], outputRange: [1, 1.12, 1.03, 1] }) }, { translateY: value.interpolate({ inputRange: [0, .35, .65, 1], outputRange: [0, -6, 0, 0] }) }] };
    case 'titret': return { transform: [{ translateX: value.interpolate({ inputRange: [0, .2, .4, .6, .8, 1], outputRange: [0, -2, 2, -2, 2, 0] }) }, { rotate: value.interpolate({ inputRange: [0, .2, .4, .6, .8, 1], outputRange: ['0deg', '-2deg', '2deg', '-2deg', '2deg', '0deg'] }) }] };
    case 'nefes': return { transform: [{ scale: value.interpolate({ inputRange: [0, .5, 1], outputRange: [1, 1.035, 1] }) }] };
  }
}
