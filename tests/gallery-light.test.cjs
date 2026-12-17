const {test} = require('node:test');
const assert = require('node:assert/strict');
const {uiOrtami,nodes} = require('./ui-harness.cjs');
const flush = () => new Promise(resolve => setImmediate(resolve));

function setup() {
  const log = [], timers = new Map();
  let now = 0, app, status, id = 0;
  const sphere = {send: async cmd => { log.push(cmd); return true; }};
  const h = uiOrtami({
    'services/edgeSphere': {
      nativeSphere: () => sphere,
      subscribeSphereStatus: cb => { status = cb; cb('idle'); return () => { status = null; }; },
      observeSphereBattery: () => () => {},
    },
  }, {
    Date: class extends Date {static now(){return now;}},
    setTimeout(fn,ms){ timers.set(++id,{fn,ms}); return id; },
    clearTimeout(key){ timers.delete(key); },
  });
  const rn = h.yukle('react-native');
  rn.Platform.OS = 'android';
  rn.AppState = {currentState:'active',addEventListener(_,cb){app=cb;return {remove(){app=null;}};}};
  const light = h.yukle('services/galleryLight').galleryLight;
  return {h,light,log,sphere,timers, status:s=>status(s), app:s=>app(s),
    cleaned:()=> !app && !status && !timers.size,
    async tick(ms=1000){
      await flush();
      assert.equal(timers.size,1);
      const [key,t] = [...timers][0];
      assert.equal(t.ms,ms);
      timers.delete(key); now+=ms; t.fn(); await flush();
    }};
}

test('Galeri: 8 filtre mevcut ESP32 komutlarına gider, Tümü ışığı bırakır', async()=>{
  const x=setup(), {h,log}=x;
  let tree=h.mount('src/app/galeri');
  const select=label=>{
    nodes(tree,n=>n.props?.accessibilityLabel===label)[0].props.onPress();
    tree=h.render();
  };
  x.status('connected');
  assert.deepEqual(log,[]);
  const codes=['anger','shame','joy','disgust','sadness','surprise','fear','alexithymia'];
  for(const [i,item] of h.yukle('constants/duyguSunumu').DUYGU_SUNUMU.entries()){
    select(item.ad); await flush();
    assert.equal(log.at(-1),codes[i]);
  }
  assert.deepEqual(log,codes);
  select('Tümü'); await flush();
  assert.equal(log.at(-1),'off');
  h.unmount(); assert.ok(x.cleaned());
});

test('Galeri: bağlantı, arka plan, dönüş, pil render ve odak kaybı',async()=>{
  const x=setup(),{h,log}=x;
  const tree=h.mount('src/app/galeri');
  nodes(tree,n=>n.props?.accessibilityLabel==='Neşe')[0].props.onPress();
  h.render(); assert.deepEqual(log,[]);
  x.status('connected'); await flush();
  x.status('connected'); h.render(); h.render();
  await x.tick(); await x.tick();
  x.app('background'); x.app('inactive'); await flush();
  assert.equal(x.timers.size,0);
  x.app('active'); await flush();
  x.status('idle'); assert.equal(x.timers.size,0);
  x.status('connected'); await flush(); h.unmount();
  assert.deepEqual(log,['joy','off','joy','off','joy','joy','off']);
  assert.ok(x.cleaned());
});

test('Galeri: geç ACK sırasında ara renkleri atla, NFC/analiz ışığını kapatma',async()=>{
  const x=setup(),{light,log}=x;
  let done;
  const g=light.open(c=>{log.push(c);return new Promise(r=>{done=r;});});
  for(const f of ['anger','fear','joy'])g.update(f,true,true);
  assert.deepEqual(log,['anger']);done(true);await flush();
  assert.deepEqual(log,['anger','joy']);
  const ack=done;
  const releaseNfc=light.hold(), releasePhoto=light.hold();
  log.push('analyzing'); releaseNfc(); ack(true);await flush();
  g.close();releasePhoto();
  assert.deepEqual(log,['anger','joy','off','analyzing']);
  assert.equal(x.timers.size,0);
});

test('Galeri: kayıt onayının 10 saniyelik LED süresini bekle',async()=>{
  const x=setup(), release=x.light.hold();
  const g=x.light.open(x.sphere.send);
  g.update('fear',true,true);
  x.light.protectConfirmation(); release();
  assert.deepEqual(x.log,[]); await x.tick(10000);
  assert.deepEqual(x.log,['fear']);g.close();
  assert.equal(x.timers.size,0);
});

test('Galeri: başarısız BLE yazısı sık tekrarlanmaz, eski ekran yeni ışığı kesmez',async()=>{
  const x=setup();
  const a=x.light.open(async()=>{throw Error('BLE');});
  a.update('joy',true,true); await x.tick(3000);
  const b=x.light.open(x.sphere.send);
  b.update('shame',true,true);await flush();a.close();
  assert.deepEqual(x.log,['shame']);b.close();
  assert.deepEqual(x.log,['shame','off']);assert.equal(x.timers.size,0);
});
