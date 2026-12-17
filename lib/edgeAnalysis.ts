import { DUYGU_SUNUMU, duyguSunumu, type DuyguKodu, type ModelDuyguKodu } from '../constants/duyguSunumu';
import { associateFaces, detectFaces, detectPeople, type Face, type Run } from './edgeDetection';
import { alignFace, classifierInput, crop, emotieffFaceInput, tensor, type Box, type Rgb } from './edgeImage';

const PEOPLE = ['anger','shame','joy','disgust','sadness','surprise','fear'] as const;
const SCENES = ['amusement','awe','contentment','excitement','anger','disgust','fear','sadness'] as const;
const DIRECT: readonly string[] = ['anger','disgust','fear','sadness'];
const SEMANTIC: Partial<Record<string,ModelDuyguKodu>> = {
  awe:'surprise', amusement:'joy', contentment:'joy', excitement:'joy',
};
export const EDGE_CHOICES = DUYGU_SUNUMU.map(option => ({
  emotion:option.kod, label:'secimAdi' in option ? option.secimAdi : option.ad,
}));
type Model = 'A22' | 'A30.4' | 'A31.3';
type Reason = 'low_score' | 'close_top_two' | 'three_or_more_close' | 'unmapped_scene_label' | 'model_disagreement';
export type Thresholds = { minimumScore:number; closeGap:number };
export const EDGE_THRESHOLDS = {
  person:{minimumScore:.60,closeGap:.10},scene:{minimumScore:.60,closeGap:.10},
};

function confidence<T extends {score:number}>(ranked:T[], {minimumScore, closeGap}:Thresholds) {
  const nearTop=ranked.filter(item=>ranked[0].score-item.score<=closeGap+1e-12);
  const reasons:Reason[]=[];
  if(ranked[0].score<minimumScore) reasons.push('low_score');
  if(nearTop.length===2) reasons.push('close_top_two');
  if(nearTop.length>=3) reasons.push('three_or_more_close');
  return {nearTop,reasons};
}

function probabilities(logits:Float32Array, classCount:number) {
  if (!logits || logits.length !== classCount || !logits.every(Number.isFinite)) throw new Error('Model skor boyutları geçersiz.');
  const peak = Math.max(...logits), weights=Array.from(logits,value=>Math.exp(value-peak));
  const sum=weights.reduce((a,b)=>a+b,0);
  return weights.map(weight=>weight/sum);
}

export function decideScores(logits:Float32Array, model:Model, thresholds?:Thresholds) {
  const analysisType = model === 'A31.3' ? 'scene' : 'person';
  const labels = analysisType === 'scene' ? SCENES : PEOPLE;
  const {minimumScore,closeGap} = thresholds ?? EDGE_THRESHOLDS[analysisType];
  const scores=probabilities(logits,labels.length);
  const originalScores=labels.map((emotion,i)=>({emotion,score:scores[i]}));
  const ranked=[...originalScores].sort((a,b)=>b.score-a.score);
  const first=ranked[0], second=ranked[1];
  const scoreGap=first.score-second.score;
  const {nearTop:close,reasons}=confidence(ranked,{minimumScore,closeGap});
  const nearTop=close.map(item=>item.emotion);
  const direct = (emotion:string):ModelDuyguKodu|null => analysisType==='person'||DIRECT.includes(emotion) ? emotion as ModelDuyguKodu : null;
  const directAppEmotion=direct(first.emotion);
  if(!directAppEmotion) reasons.push('unmapped_scene_label');
  return {
    analysisType,modelVersion:model,originalEmotion:first.emotion,originalScores,topTwo:[first,second],
    scoreGap,directAppEmotion,fallbackUsed:model==='A22',
    decision:{ uncertain:reasons.length>0,reasons,nearTop,userConfirmationRequired:true,
      highlightManualChoice:nearTop.length>=3||!directAppEmotion,
      suggestions:ranked.slice(0,nearTop.length>=2 ? 2 : 1).map(({emotion,score})=>({
        sourceLabel:emotion,sourceScore:score,appEmotion:direct(emotion)??SEMANTIC[emotion],
        mapping:direct(emotion) ? 'direct' as const : 'semantic_suggestion' as const,
      })),manualOptions:EDGE_CHOICES,thresholds:{minimumScore,closeGap}},
  };
}

export function decideFusion(faceLogits:Float32Array, personLogits:Float32Array) {
  const face=probabilities(faceLogits,PEOPLE.length), person=probabilities(personLogits,PEOPLE.length);
  const originalScores=PEOPLE.map((emotion,i)=>({emotion,score:.75*face[i]+.25*person[i]}));
  const ranked=[...originalScores].sort((a,b)=>b.score-a.score);
  const topTwo=ranked.slice(0,2);
  const thresholds={...EDGE_THRESHOLDS.person};
  const {nearTop,reasons}=confidence(ranked,thresholds);
  const faceTop=PEOPLE[face.indexOf(Math.max(...face))];
  const personTop=PEOPLE[person.indexOf(Math.max(...person))];
  if(faceTop!==personTop) reasons.push('model_disagreement');
  return {
    analysisType:'person' as const,modelVersion:'emotieff-seed42+a22' as const,scoreUsage:'ranking_only' as const,
    originalEmotion:topTwo[0].emotion,originalScores,topTwo,scoreGap:topTwo[0].score-topTwo[1].score,
    directAppEmotion:topTwo[0].emotion,fallbackUsed:false,
    decision:{userConfirmationRequired:true,manualOptions:EDGE_CHOICES,
      uncertain:reasons.length>0,reasons,thresholds,faceTop,personTop,
      nearTop:nearTop.map(item=>item.emotion),highlightManualChoice:reasons.length>0,
      suggestions:topTwo.map(({emotion,score})=>({
        sourceLabel:emotion,sourceScore:score,appEmotion:emotion,mapping:'direct' as const,
      }))},
  };
}

export type Prediction = ReturnType<typeof decideScores> | ReturnType<typeof decideFusion>;
export function initialEmotion(prediction:Prediction) {
  return prediction.decision.uncertain ? undefined : rankedAppEmotions(prediction)[0];
}
type Target = {id:string; personId?:number; box?:Box; faceStatus?:string; prediction:Prediction};

export function rankedAppEmotions(prediction:Prediction): ModelDuyguKodu[] {
  const ranked = [...prediction.originalScores].sort((a,b)=>b.score-a.score);
  const mapped = ranked.flatMap(({emotion})=> {
    const appEmotion = prediction.analysisType === 'person' || DIRECT.includes(emotion)
      ? emotion as ModelDuyguKodu : SEMANTIC[emotion];
    return appEmotion ? [appEmotion] : [];
  });
  return [...new Set(mapped)].slice(0,2);
}

function output(outputs:Awaited<ReturnType<Run>>, expected:number) {
  const values=Object.values(outputs);
  if(values.length!==1||values[0].data.length!==expected||!values[0].data.every(Number.isFinite)) {
    throw new Error('Model çıktı sözleşmesi değişmiş.');
  }
  return values[0].data;
}

export async function analyzeEdge(image:Rgb, run:Run, faceModelEnabled:boolean, {
  includeGroupScene = true, faceFusionEnabled = false,
} = {}) {
  const start=performance.now();
  if (image.width<1 || image.height<1 || image.width*image.height*3!==image.pixels.length) {
    throw new Error('Görüntü boyutları geçersiz.');
  }
  const people=await detectPeople(image,run);
  let observations:Face[][]=[];
  let faceUnavailable=false;
  try {
    for (const person of people) observations.push(await detectFaces(image,person.box,run));
  } catch (problem) {
    if (!faceFusionEnabled) throw problem;
    console.warn('Yüz tespiti kullanılamadı.',problem);
    observations=people.map(()=>[]);
    faceUnavailable=true;
  }
  const owned=associateFaces(people,observations);
  const targets:Target[]=[];
  for (const [i,person] of owned.people.entries()) {
    const personCrop=crop(image,person.box);
    const aligned=person.face ? alignFace(personCrop,person.face.points.map(([x,y])=>[x-person.box[0],y-person.box[1]])) : null;
    let faceStatus:string=faceUnavailable ? 'face_model_unavailable' : person.faceStatus;
    if (person.face && !aligned) faceStatus='alignment_failed';
    let prediction:Prediction;
    const personLogits=async ()=>output(await run('a22',classifierInput(personCrop,'person'),[1,3,224,224]),7);
    if (aligned && faceFusionEnabled && !faceUnavailable) {
      const a22=await personLogits();
      try {
        const vector=output(await run('emotieff_encoder',emotieffFaceInput(aligned),[1,3,224,224]),1280);
        const face=output(await run('emotieff_head',vector,[1,1280]),7);
        prediction=decideFusion(face,a22);
      } catch (problem) {
        console.warn('Yüz modeli kullanılamadı.',problem);
        faceUnavailable=true;
        faceStatus='face_model_unavailable';
        prediction=decideScores(a22,'A22');
      }
    } else if (aligned && !faceFusionEnabled && faceModelEnabled) {
      const vector=output(await run('face_encoder',tensor(aligned,'rgb'),[1,3,224,224]),512);
      prediction=decideScores(output(await run('face_head',vector,[1,512]),7),'A30.4');
    } else {
      if (aligned && !faceUnavailable) faceStatus='face_model_disabled';
      prediction=decideScores(await personLogits(),'A22');
    }
    targets.push({id:`person:${i+1}`,personId:i+1,box:person.box,faceStatus,prediction});
  }
  if (!owned.people.length || (includeGroupScene && owned.people.length > 1)) {
    targets.push({id:'scene',prediction:decideScores(output(await run('scene',classifierInput(image,'scene'),[1,3,224,224]),8),'A31.3')});
  }
  if (typeof __DEV__ !== 'undefined' && __DEV__) {
    console.debug('[EdgeAI] kişi eşleşmeleri', targets.filter(target => target.personId !== undefined).map(target => ({
      id: target.id,
      personId: target.personId,
      box: target.box,
      faceStatus: target.faceStatus,
      emotion: target.prediction.originalEmotion,
      score: target.prediction.topTwo[0]?.score,
      model: target.prediction.modelVersion,
    })));
  }
  return { schemaVersion:1, personCount:owned.people.length, faceCount:owned.faceCount,
    personDetection:owned.people.length ? 'detected' : 'none_detected', targets,
    selectionRequired:targets.length>1, analysisMs:performance.now()-start };
}

export type EdgeAnalysis = Awaited<ReturnType<typeof analyzeEdge>>;

export function edgeFeedback(analysis:EdgeAnalysis, analysisId:string, targetId:string, emotion:DuyguKodu) {
  const target=analysis.targets.find(item=>item.id===targetId);
  const category=duyguSunumu(emotion);
  if (!target || !category) throw new Error('Hedef veya duygu seçimi geçersiz.');
  return {schemaVersion:1,analysisId,targetId,prediction:JSON.parse(JSON.stringify(target.prediction)) as Prediction,
    userSelectedEmotion:emotion,finalEmotion:emotion,sphereColor:category.zemin};
}
