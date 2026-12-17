import { requireOptionalNativeModule } from 'expo';
import { Directory, File, Paths } from 'expo-file-system';
import type { InferenceSession } from 'onnxruntime-react-native';
import { analyzeEdge } from '../lib/edgeAnalysis';
import type { Run } from '../lib/edgeDetection';
import { edgeFaceEnabled, edgeFusionEnabled } from '../constants/edgeBuild';

const MODELS = {
  a22:['a22_person.onnx',44712304,'60b9dc4f6b31b077e788f63f7c1d0c192349afd9d615751c2e9da8e0c0a9c9f0'],
  scene:['a31_3_scene.onnx',44713263,'8b18634e3d5f1fc1a7b146e5a2d26e57f47cd3cab03f7c7fadc8f8a0e15131c8'],
  nanodet:['nanodet.onnx',3800954,'4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186'],
  yunet_dynamic:['yunet_dynamic.onnx',229746,'21642bd2e3f563a5ff4245f72ff8411c590e764ed8a301b9a9f8111ef551348d'],
  face_encoder:['a30_4_encoder.onnx',44895461,'7db70d078141af33ec36a24624c514079a5f7d2ec055f9233f66c473f391579d'],
  face_head:['a30_4_head.onnx',14587,'09bbb030cab18c079b71e013bd825da59aa945fa3fd0f618af9911561bcfc40a'],
  emotieff_encoder:['emotieff_b0_encoder.onnx',15998534,'f87a7d2146202c10f59b7609ff4251d68f79ebfc0152426783ea7ee9aed6fe9c'],
  emotieff_head:['emotieff_seed42_head.onnx',36094,'eedfcca878e0c64066158855bea189688fb8ac6ead8ee0a91150135b7479a88e'],
} as const;
type Key=keyof typeof MODELS;
type NativeEdge = {
  decodeRgb(uri:string):Promise<Uint8Array>;
  modelSourceName(uri:string):Promise<string|null>;
  verifiedModelPath(uri:string,size:number,sha:string):Promise<string>;
  verifiedBundledFacePath?(uri:string,size:number,sha:string):Promise<string>;
  installBundledModel?(name:string,size:number,sha:string):Promise<string>;
  installModel(source:string,destination:string,size:number,sha:string):Promise<void>;
};

function nativeEdge() {
  const native = requireOptionalNativeModule<NativeEdge>('EdgeImage');
  if (!native) throw new Error('Edge AI için yerel Android test derlemesi gerekiyor.');
  return native;
}

function modelRoot() { return new Directory(Paths.document,'edge-models-a32-2'); }

const requiredModels: Key[] = ['nanodet', 'yunet_dynamic', 'a22', 'scene'];
const libreFaceEnabled = !edgeFusionEnabled && edgeFaceEnabled;
if (libreFaceEnabled) requiredModels.push('face_encoder', 'face_head');
if (edgeFusionEnabled) requiredModels.push('emotieff_encoder', 'emotieff_head');

export function localPhotoAnalysisAvailable() {
  return Boolean(requireOptionalNativeModule<NativeEdge>('EdgeImage'));
}

export function edgeModelsInstalled() {
  return requiredModels.every(key => new File(modelRoot(), MODELS[key][0]).exists);
}

/**
 * Installs the models shipped in the APK into the app-private directory.
 * This is intentionally separate from importEdgeModels(), which remains as a
 * backwards-compatible recovery path for older development builds.
 */
export async function installBundledModels() {
  const native = nativeEdge();
  const directory = modelRoot();
  directory.create({idempotent:true, intermediates:true});
  if (!native.installBundledModel) throw new Error('Bu Android derlemesi gömülü model kurulumunu desteklemiyor.');
  for (const key of requiredModels) {
    const [name,size,sha] = MODELS[key];
    await native.installBundledModel(name,size,sha);
  }
  return requiredModels.length;
}

export async function importEdgeModels() {
  const native=nativeEdge();
  const source=await Directory.pickDirectoryAsync();
  const files=new Map<string,string>();
  for (const file of source.list()) if(file instanceof File) {
    const name=await native.modelSourceName(file.uri);
    if(name) files.set(name,file.uri);
  }
  const missing=requiredModels.map(key=>MODELS[key][0]).filter(name=>!files.has(name));
  if(missing.length) throw new Error(`Model klasöründe eksik dosyalar var: ${missing.join(', ')}`);
  const directory=modelRoot();
  directory.create({idempotent:true,intermediates:true});
  for(const key of requiredModels) {
    const [name,size,sha]=MODELS[key];
    await native.installModel(files.get(name)!,new File(directory,name).uri,size,sha);
  }
  return requiredModels.length;
}

export async function runEdgePhoto(uri:string) {
  const started=performance.now();
  const native=nativeEdge();
  const bytes=await native.decodeRgb(uri);
  if(bytes.byteLength<8) throw new Error('Görüntü verisi okunamadı.');
  const header=new DataView(bytes.buffer,bytes.byteOffset,8);
  const width=header.getInt32(0,true),height=header.getInt32(4,true);
  const rgb={width,height,pixels:bytes.subarray(8)};
  const ort=await import('onnxruntime-react-native');
  const sessions=new Map<Key,InferenceSession>();
  const loads:Partial<Record<Key,number>>={};
  const runs:Partial<Record<Key,number>>={};
  let activeClassifier:Key|undefined;
  const directory=modelRoot();
  const run:Run=async (key,input,shape) => {
    if(key==='a22'||key==='scene'||key==='face_encoder') {
      if(activeClassifier && activeClassifier!==key) {
        await sessions.get(activeClassifier)?.release();
        sessions.delete(activeClassifier);
      }
      activeClassifier=key;
    }
    let session=sessions.get(key);
    if(!session) {
      const time=performance.now();
      const [name,size,sha]=MODELS[key];
      const uri=new File(directory,name).uri;
      const optionalFace=key==='emotieff_encoder'||key==='emotieff_head';
      const path=optionalFace && native.verifiedBundledFacePath
        ? await native.verifiedBundledFacePath(uri,size,sha)
        : await native.verifiedModelPath(uri,size,sha);
      session=await ort.InferenceSession.create(path,{intraOpNumThreads:2,interOpNumThreads:1});
      loads[key]=(loads[key]??0)+performance.now()-time;
      sessions.set(key,session);
    }
    if(session.inputNames.length!==1) throw new Error('Model tek girdi beklemeli.');
    const time=performance.now();
    const result=await session.run({[session.inputNames[0]]:new ort.Tensor('float32',input,shape)});
    runs[key]=(runs[key]??0)+performance.now()-time;
    return Object.fromEntries(Object.entries(result).map(([name,value])=>{
      const data=value.data;
      if(!(data instanceof Float32Array)) throw new Error('Model çıktısı FP32 olmalı.');
      return [name,{data,dims:value.dims}];
    }));
  };
  try {
    const result=await analyzeEdge(rgb,run,libreFaceEnabled,{
      includeGroupScene:false,faceFusionEnabled:edgeFusionEnabled,
    });
    return {...result,totalMs:performance.now()-started,modelLoadMs:loads,modelRunMs:runs};
  } finally {
    await Promise.allSettled([...sessions.values()].map(session=>session.release()));
  }
}
