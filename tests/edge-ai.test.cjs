const { test } = require('node:test');
const assert = require('node:assert/strict');
const { uiOrtami, nodes, metin } = require('./ui-harness.cjs');
const h = uiOrtami({}, { performance });
const { analyzeEdge, decideScores, decideFusion, initialEmotion, edgeFeedback } = h.yukle('lib/edgeAnalysis');
const { photoEmotionTarget, suggestedEmotions } = h.yukle('lib/edgePresentation');
const { associateFaces, removeNestedPersonDuplicates } = h.yukle('lib/edgeDetection');
const { alignFace, classifierInput, resize, tensor } = h.yukle('lib/edgeImage');
const image = { width: 416, height: 416, pixels: new Uint8Array(416*416*3) };

test('Demo cards preserve decision order and never add a second or duplicate suggestion', () => {
  const single = decideScores(Float32Array.from([0,0,5,0,0,0,0]), 'A22');
  assert.deepEqual(Array.from(suggestedEmotions(single)), ['joy']);
  const duplicate = decideScores(Float32Array.from([1,-3,-3,.9,-3,-3,-3,-3]), 'A31.3');
  assert.equal(duplicate.decision.suggestions.length, 2);
  assert.deepEqual(Array.from(suggestedEmotions(duplicate)), ['joy']);
});

test('Photo suggestion uses person consensus, breaks a tie by score and uses the scene when no person is found', () => {
  const joy = decideScores(Float32Array.from([0,0,3,0,0,0,0]), 'A22');
  const strongerJoy = decideScores(Float32Array.from([0,0,4,0,0,0,0]), 'A22');
  const anger = decideScores(Float32Array.from([6,0,0,0,0,0,0]), 'A22');
  const scene = { id: 'scene', prediction: decideScores(Float32Array.from([0,0,0,0,0,0,8,0]), 'A31.3') };
  const person1 = { id: 'person:1', personId: 1, prediction: anger };
  const person2 = { id: 'person:2', personId: 2, prediction: joy };
  const person3 = { id: 'person:3', personId: 3, prediction: strongerJoy };
  assert.equal(photoEmotionTarget([scene]), scene);
  assert.equal(photoEmotionTarget([scene, person2]), person2);
  assert.equal(photoEmotionTarget([person2, scene, person1]), person1);
  assert.equal(photoEmotionTarget([person1, person2, person3, scene]), person3);
});

function analysisUi(overrides = {}) {
  class AnimatedValue {
    constructor(value) { this.value = value; }
    setValue(value) { this.value = value; }
    stopAnimation() {}
    interpolate() { return this; }
  }
  const animation = () => ({ start: callback => callback?.({ finished: true }), stop() {} });
  return uiOrtami({
    'react-native': {
      ...Object.fromEntries(['ActivityIndicator','Image','Pressable','ScrollView','Text','View'].map(key => [key,key])),
      Platform: { OS: 'android' }, StyleSheet: { create: styles => styles }, useWindowDimensions: () => ({ width: 390, height: 844 }),
      Animated: { View: 'AnimatedView', Text: 'AnimatedText', Value: AnimatedValue, timing: animation, spring: animation,
        sequence: () => animation(), parallel: () => animation(), delay: () => animation() },
      Easing: { out: easing => easing, inOut: easing => easing, quad: value => value, cubic: value => value, back: () => value => value },
      AccessibilityInfo: { isReduceMotionEnabled: async () => false, addEventListener: () => ({ remove() {} }) },
    },
    'expo-image-picker': {
      launchImageLibraryAsync: async () => ({ assets: [{ uri: 'file:///fixture.jpg', width: 800, height: 600 }] }),
    },
    'expo-file-system': {},
    'services/edgeSphere': { nativeSphere() { throw new Error('Unavailable client tried to load native BLE'); } },
    'services/edgeRuntime': { localPhotoAnalysisAvailable: () => false },
    ...overrides,
  }, { setTimeout: callback => callback() });
}

function press(tree, label) {
  const control = nodes(tree, node => node.type === 'Pressable' && (metin(node).trim() === label || node.props.accessibilityLabel === label)).at(0);
  assert.ok(control, label);
  assert.equal(Boolean(control.props.disabled), false, label);
  control.props.onPress();
}

const settle = () => new Promise(resolve => setImmediate(resolve));

test('Gallery battery indicator uses the existing BLE snapshot, honors thresholds and clears on disconnect', async () => {
  let notify, giveSnapshot, removed = 0, subscriptions = 0;
  const ui = analysisUi({
    expo: { requireOptionalNativeModule: name => {
      assert.equal(name, 'EdgeSphere');
      return {
        batteryLevel: () => new Promise(resolve => { giveSnapshot = resolve; }),
        addListener: (event, listener) => {
          assert.equal(event, 'onBattery');
          subscriptions++;
          notify = listener;
          return { remove: () => { removed++; } };
        },
      };
    } },
    'services/edgeSphere': undefined,
  });
  const indicator = () => nodes(ui.render(), node => node.type === 'Text')[0];
  const check = (label, color) => {
    const node = indicator();
    assert.equal(metin(node), label);
    assert.equal(node.props.style.at(-1).color, color);
  };
  ui.mount('components/FotografGaleriEkrani', 'KurePilGostergesi');
  await settle();
  check('--', '#626873');
  notify({ level: 21 });
  giveSnapshot(70);
  await settle();
  check('%21', '#217347');
  for (const [level, color] of [[20, '#A34C08'], [11, '#A34C08'], [10, '#B42318'], [0, '#B42318']]) {
    notify({ level });
    check('%' + level, color);
  }
  notify({ level: null });
  check('--', '#626873');
  assert.equal(subscriptions, 1);
  ui.unmount();
  assert.equal(removed, 1);
});

test('Gallery battery stays unavailable when the Expo preview has no native BLE module', async () => {
  const ui = analysisUi({
    expo: { requireOptionalNativeModule: () => null },
    'services/edgeSphere': undefined,
  });
  ui.mount('components/FotografGaleriEkrani', 'KurePilGostergesi');
  await settle();
  assert.match(metin(ui.render()), /--/);
  ui.unmount();
});

test('Client without native analysis cannot choose a photo or see simulated results', () => {
  const ui = analysisUi();
  const tree = ui.mount('src/app/fotograf-analizi');
  assert.match(metin(tree), /Anı Küresi’nin Android uygulamasını aç/);
  assert.doesNotMatch(metin(tree), /Demo verisi|Fotoğraf seç|Neşe|Şaşkınlık/);
  ui.unmount();
});

for (const scenario of ['group','uncertain','switch']) test(scenario==='switch' ? 'F19.1 separate suggestions and drafts per person, persist confirmed target only' : scenario==='uncertain' ? 'F19 uncertain suggestion needs explicit selection before storage and sphere' : 'Android UI saves confirmed group photos in both gallery views and opens the gallery', async () => {
  const commands = [], writes = [];
  const entries = new Map(), files = new Map();
  const uncertain = scenario !== 'group';
  const prediction = uncertain ? decideFusion(Float32Array.of(0,0,8,0,0,0,0),Float32Array.of(8,0,0,0,0,0,0)) : decideScores(Float32Array.from([0,0,5,0,0,0,0]), 'A22');
  const result = { selectionRequired: scenario !== 'uncertain', targets: scenario==='switch' ? [
    {id:'person:2',personId:2,box:[0,0,50,50],prediction},
    {id:'person:1',personId:1,box:[60,0,100,50],prediction:decideFusion(Float32Array.of(0,0,0,5,5.1,0,0),Float32Array.of(0,0,0,5,5.1,0,0))},
  ] : uncertain ? [{id:'person:2', personId:2, prediction}] : [
    { id: 'person:1', personId: 1, prediction: decideScores(Float32Array.from([0,0,3,0,0,0,0]), 'A22') },
    { id: 'person:2', personId: 2, prediction },
    { id: 'scene', prediction: decideScores(Float32Array.from([0,0,0,0,0,0,8,0]), 'A31.3') },
  ] };
  class Directory { constructor(...parts) { this.name = parts.slice(1).join('/'); } create() {} }
  class File {
    constructor(directory, name) { this.directory = directory; this.uri = 'file:///' + directory.name + '/' + name; }
    get exists() { return files.has(this.uri); }
    create() {}
    write(data) {
      if (typeof data === 'string') writes.push([this.directory.name, JSON.parse(data)]);
      else files.set(this.uri, data);
    }
    delete() { files.delete(this.uri); }
  }
  const ui = analysisUi({
    'expo-file-system': { Directory, File, Paths: { document: 'fixture' } },
    'services/galleryDetailService': undefined,
    '@react-native-async-storage/async-storage': { __esModule: true, default: {
      getAllKeys: async () => [...entries.keys()],
      getItem: async key => entries.get(key) ?? null,
      setItem: async (key, value) => entries.set(key, value),
      removeItem: async key => entries.delete(key),
    } },
    'services/photoService': { fotografiHazirla: async photo => {
      assert.equal(photo.uri, 'file:///fixture.jpg');
      return new ArrayBuffer(3);
    } },
    'services/edgeRuntime': {
      localPhotoAnalysisAvailable: () => true,
      edgeModelsInstalled: () => true,
      runEdgePhoto: async uri => {
        assert.equal(uri, 'file:///fixture.jpg');
        return result;
      },
    },
    'services/edgeSphere': { nativeSphere: () => ({
      status: async () => 'connected',
      addListener: () => ({ remove() {} }),
      send: async command => { commands.push(command); return true; },
    }) },
  });
  press(ui.mount('src/app/fotograf-analizi'), 'Fotoğraf seç');
  await settle();
  assert.match(metin(ui.render()), /Neşe/);
  if (scenario!=='switch') assert.doesNotMatch(metin(ui.render()), /Kimi değerlendirelim|Kişi 2|Tüm fotoğraf|Korku/);
  if (uncertain) {
    assert.match(metin(ui.render()), /Tahmin belirsiz/);
    assert.match(metin(ui.render()), /Önce bir duygu seç/);
    assert.doesNotMatch(metin(ui.render()), /Duyguyu onayla/);
    assert.deepEqual(commands,['analyzing']);
    assert.equal(entries.size,0);
    assert.equal(writes.filter(([dir])=>dir==='edge-feedback-a32-2').length,0);
  }
  assert.equal(writes.length,0);
  assert.deepEqual(commands,['analyzing']);
  if (uncertain) {
    assert.match(metin(ui.render()), /Öfke/);
    assert.match(metin(ui.render()), /Henüz emin değilim/);
    const checked = label => nodes(ui.render(), n=>n.type==='Pressable' && n.props.accessibilityLabel===label)[0].props.accessibilityState.checked;
    assert.equal(checked('Neşe'),false);
    assert.equal(checked('Öfke'),false);
    press(ui.render(), 'Öfke');
    assert.equal(checked('Öfke'),true);
    assert.match(metin(ui.render()), /Duyguyu onayla/);
    if (scenario==='switch') {
      press(ui.render(),'Soldan 2. kişi');
      assert.match(metin(ui.render()),/Önce bir duygu seç/);
      assert.match(metin(ui.render()),/Üzüntü/);
      assert.match(metin(ui.render()),/Tiksinti/);
      assert.doesNotMatch(metin(ui.render()),/Neşe/);
      press(ui.render(),'Tiksinti');
      press(ui.render(),'Soldan 1. kişi');
      assert.equal(checked('Öfke'),true);
      assert.match(metin(ui.render()),/Duyguyu onayla/);
      assert.doesNotMatch(metin(ui.render()),/Tiksinti/);
    }
  }
  assert.equal(writes.length,0);
  assert.equal(entries.size,0);
  assert.deepEqual(commands,['analyzing']);
  press(ui.render(), 'Diğer duygular');
  press(ui.render(), 'Korku');
  press(ui.render(), 'Duyguyu onayla');
  await settle();
  const savedTree = ui.render();
  assert.match(metin(savedTree), /Anın kaydedildi!/);
  assert.match(metin(savedTree), /KORKU/);
  assert.equal(nodes(savedTree, node => node.props?.testID === 'duygu-dusunce-balonu').length, 0);
  assert.deepEqual(commands, ['analyzing', 'fear']);
  assert.equal(writes.filter(([dir])=>dir==='edge-feedback-a32-2').length,1);
  const feedback = writes.find(([directory]) => directory === 'edge-feedback-a32-2')[1];
  assert.equal(feedback.targetId, 'person:2');
  assert.equal(feedback.finalEmotion, 'fear');
  assert.equal(feedback.prediction.originalEmotion, 'joy');
  assert.equal(feedback.prediction.originalScores.length, 7);
  press(ui.render(), 'Galeri');
  assert.equal(ui.yollar.at(-1), '/galeri');
  const { galeriyiGetir } = ui.yukle('services/galleryService');
  const { galeriDetayiniGetir, galeriBilgileriniGuncelle } = ui.yukle('services/galleryDetailService');
  const { galeriFotograflariniSil } = ui.yukle('services/galleryDeleteService');
  const signal = new AbortController().signal;
  const all = await galeriyiGetir('user-a', 'tumu', 0, signal, false, true);
  const joy = await galeriyiGetir('user-a', 'joy', 0, signal, false, true);
  const fear = await galeriyiGetir('user-a', 'fear', 0, signal, false, true);
  const photo = all.anilar[0];
  assert.equal(all.anilar.length, 1);
  assert.equal(fear.anilar[0].id, photo.id);
  assert.equal(joy.anilar.length, 0);
  assert.equal((await galeriDetayiniGetir('user-a', photo.id, signal)).ani.fotograflar[0].url, photo.kapak);
  await assert.rejects(galeriDetayiniGetir('user-b', photo.id, signal));
  const updated = await galeriBilgileriniGuncelle('user-a', photo.id, { baslik: 'Gezi', aciklama: '', tarih: photo.tarih });
  assert.equal(updated.title, 'Gezi');
  await galeriFotograflariniSil('user-a', [photo]);
  assert.equal(entries.size, 0);
  assert.equal(files.size, 0);
  ui.unmount();
  assert.deepEqual(commands, ['analyzing', 'fear']);
});

function runner(detections, calls) {
  return async (model, input, shape) => {
    calls.push(model);
    assert.equal(input.length, shape.reduce((a,b)=>a*b));
    if (model === 'nanodet') {
      const out = {};
      for (const count of [2704,676,169]) {
        out[`scores${count}`] = { data: new Float32Array(count*80), dims:[1,count,80] };
        out[`boxes${count}`] = { data: new Float32Array(count*32), dims:[1,count,32] };
      }
      for (const index of detections) out.scores169.data[index*80] = .91;
      return out;
    }
    if (model === 'yunet_dynamic') {
      const out = {};
      for (const stride of [8,16,32]) {
        const count = shape[2]*shape[3]/(stride*stride);
        for (const [key,width] of [['cls',1],['obj',1],['bbox',4],['kps',10]]) {
          out[`${key}_${stride}`] = { data:new Float32Array(count*width), dims:[1,count,width] };
        }
      }
      return out;
    }
    const values = model === 'scene' ? [0,3,0,0,0,0,0,0] : [0,0,3,0,0,0,0];
    return { logits:{ data:Float32Array.from(values),dims:[1,values.length] } };
  };
}

test('Android Edge AI preserves scene, single person fallback and group targets without a network', async () => {
  for (const [boxes, expectedCalls, targets] of [
    [[], ['nanodet','scene'], ['scene']],
    [[80], ['nanodet','yunet_dynamic','a22'], ['person:1']],
    [[80,88], ['nanodet','yunet_dynamic','yunet_dynamic','a22','a22','scene'], ['person:1','person:2','scene']],
  ]) {
    const calls = [];
    const result = await analyzeEdge(image, runner(boxes,calls), true);
    assert.deepEqual(calls,expectedCalls);
    assert.deepEqual(Array.from(result.targets,item=>item.id),targets);
    assert.equal(result.faceCount,0);
    assert.equal(result.personCount,boxes.length);
    assert.equal(result.selectionRequired,boxes.length>1);
    assert.ok(result.targets.filter(item=>item.personId).every(item=>item.prediction.fallbackUsed));
  }
  const mobileCalls = [];
  const mobileGroup = await analyzeEdge(image, runner([80,88],mobileCalls), false, { includeGroupScene: false });
  assert.equal(mobileGroup.targets.length, 2);
  assert.ok(!mobileCalls.includes('scene'));
});

test('Android decision preserves scores, close predictions and explicit gray alexithymia feedback', () => {
  const logits = values => Float32Array.from(values,value=>Math.log(value));
  const two = decideScores(logits([.43,.34,.05,.045,.045,.045,.045]),'A22');
  assert.deepEqual(Array.from(two.decision.reasons),['low_score','close_top_two']);
  assert.equal(two.decision.suggestions.length,2);
  const three = decideScores(logits([.35,.30,.26,.025,.025,.025,.015]),'A30.4');
  assert.ok(three.decision.highlightManualChoice);
  const scene = decideScores(logits([.025,.825,.025,.025,.025,.025,.025,.025]),'A31.3');
  assert.equal(scene.directAppEmotion,null);
  assert.equal(scene.decision.suggestions[0].appEmotion,'surprise');
  assert.equal(scene.decision.suggestions[0].mapping,'semantic_suggestion');
  assert.ok(!scene.originalScores.some(item=>item.emotion==='surprise'||item.emotion==='alexithymia'));
  const feedback = edgeFeedback({targets:[{id:'scene',prediction:scene}]},'fixture','scene','alexithymia');
  assert.equal(feedback.sphereColor,'#808080');
  assert.equal(feedback.finalEmotion,'alexithymia');
  assert.equal(scene.originalEmotion,'awe');
  assert.notEqual(feedback.prediction,scene);
});

test('Android RGB preprocessing and identity landmark transform preserve geometry', () => {
  const redBlue={width:2,height:1,pixels:Uint8Array.from([255,0,0,0,0,255])};
  assert.deepEqual(Array.from(tensor(redBlue,'yunet')),[0,255,0,0,255,0]);
  assert.deepEqual(Array.from(resize(redBlue,1,1).pixels),[128,0,128]);
  const person=classifierInput(redBlue,'person');
  assert.equal(person.length,3*224*224);
  assert.ok(Math.abs(person[0]-(124/255-.485)/.229)<1e-6);
  const wide={width:3,height:1,pixels:new Uint8Array(9).fill(255)};
  const letterbox=classifierInput(wide,'person');
  assert.ok(Math.abs(letterbox[73*224]-(124/255-.485)/.229)<1e-6);
  assert.ok(Math.abs(letterbox[74*224]-(1-.485)/.229)<1e-6);
  const original={width:224,height:224,pixels:new Uint8Array(224*224*3)};
  original.pixels[0]=255;
  const aligned=alignFace(original,[[74,95],[150,95],[112,138],[83,171],[141,171]]);
  assert.ok(aligned);
  assert.deepEqual(Buffer.from(aligned.pixels), Buffer.from(original.pixels));
});

test('Android A30.6 suppresses a repeated person and preserves independently observed faces', () => {
  const face=(x,y)=>({box:[x-8,y-9,x+8,y+9],points:[[x-4,y-4],[x+4,y-4],[x,y],[x-3,y+5],[x+3,y+5]],score:.95});
  const people=[{box:[0,0,80,100],score:.8},{box:[22,0,102,100],score:.91}];
  const same=face(40,26);
  assert.equal(associateFaces(people,[[same],[same]]).people.length,1);
  const group=associateFaces(people,[[face(12,26)],[face(92,26)]]);
  assert.equal(group.people.length,2);
  assert.equal(group.faceCount,2);
  assert.ok(group.people.every(p=>p.faceStatus==='accepted'));
});

test('NanoDet nested duplicate suppression keeps adjacent people and the stronger box', () => {
  const nested = removeNestedPersonDuplicates([
    { box:[10,10,110,210], score:.84 },
    { box:[22,24,98,196], score:.96 },
  ]);
  assert.equal(nested.length, 1);
  assert.equal(nested[0].score, .96);
  const adjacent = removeNestedPersonDuplicates([
    { box:[0,0,80,160], score:.91 },
    { box:[72,4,152,164], score:.90 },
  ]);
  assert.equal(adjacent.length, 2);
});

const joy19=Float32Array.of(0,0,8,0,0,0,0);
test('F19 agreement retains ranking, preselection and confirmation',()=>{
  const p=decideFusion(joy19,joy19);
  assert.equal(initialEmotion(p),'joy');
  assert.equal(p.decision.uncertain,false);
  assert.equal(p.decision.userConfirmationRequired,true);
  assert.equal(p.scoreUsage,'ranking_only');
});
test('F19 low score alone clears selection',()=>{
  const a=Float32Array.of(0,0,1.5,0,0,0,0);
  const p=decideFusion(a,a);
  assert.deepEqual(Array.from(p.decision.reasons),['low_score']);
  assert.equal(initialEmotion(p),undefined);
});
test('F19 close top two and flat neutral-like signals never infer alexithymia',()=>{
  const a=Float32Array.of(6,0,6.01,0,0,0,0);
  assert.ok(decideFusion(a,a).decision.reasons.includes('close_top_two'));
  const p=decideFusion(new Float32Array(7),new Float32Array(7));
  assert.ok(p.decision.reasons.includes('three_or_more_close'));
  assert.equal(initialEmotion(p),undefined);
  assert.ok(p.originalScores.every(s=>s.emotion!=='alexithymia'));
});
test('F19 conflicting top classes override confident preselection only',()=>{
  const anger=Float32Array.of(8,0,0,0,0,0,0);
  const p=decideFusion(joy19,anger);
  assert.ok(Math.abs(p.topTwo[0].score-(.75*Math.exp(8)+.25)/(Math.exp(8)+6))<1e-7);
  assert.deepEqual(Array.from(p.decision.reasons),['model_disagreement']);
  assert.equal(initialEmotion(p),undefined);
});
test('F19 invalid and missing outputs are rejected on either side',()=>{
  for(const a of [undefined,new Float32Array(6),new Float32Array(7).fill(NaN),new Float32Array(7).fill(Infinity)]){
    assert.throws(()=>decideFusion(a,joy19));
    assert.throws(()=>decideFusion(joy19,a));
  }
});
