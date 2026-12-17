import { crop, pad, resize, roundEven, tensor, type Box, type Point, type Rgb } from './edgeImage';

export type Output = { data: Float32Array; dims: readonly number[] };
export type Run = (model: 'nanodet' | 'yunet_dynamic' | 'a22' | 'scene' | 'face_encoder' | 'face_head'
  | 'emotieff_encoder' | 'emotieff_head',
  input: Float32Array, shape: number[]) => Promise<Record<string, Output>>;
export type Person = { box: Box; score: number };
export type Face = Person & { points: Point[] };

function area([l,t,r,b]: Box) { return Math.max(r-l, 0)*Math.max(b-t, 0); }
function overlap(a: Box, b: Box) {
  return area([Math.max(a[0],b[0]),Math.max(a[1],b[1]),Math.min(a[2],b[2]),Math.min(a[3],b[3])]);
}
function iou(a: Box, b: Box) { return overlap(a,b) / (area(a) + area(b) - overlap(a,b)); }
function centerInside(a: Box, b: Box) {
  const x = (a[0]+a[2])/2, y = (a[1]+a[3])/2;
  return x >= b[0] && x < b[2] && y >= b[1] && y < b[3];
}
function nms<T extends Person>(rows: T[], limit: number, threshold: number, box: (row: T) => Box) {
  const kept: T[] = [];
  for (const row of rows.sort((a,b) => b.score-a.score).slice(0,limit)) {
    if (kept.every(existing => !(iou(box(existing),box(row)) > threshold))) kept.push(row);
  }
  return kept;
}

// NanoDet can emit a full-person box and a tighter box for the same person
// from different feature-map strides. IoU alone may stay below the normal
// NMS threshold when their sizes differ. Only a strongly contained box is
// removed; adjacent people retain their independent boxes.
export function removeNestedPersonDuplicates(rows: Person[]) {
  const kept: Person[] = [];
  for (const row of [...rows].sort((a,b) => b.score-a.score)) {
    const duplicate = kept.some(existing => {
      const existingArea = area(existing.box), rowArea = area(row.box);
      if (!(existingArea > 0 && rowArea > 0)) return false;
      const container = existingArea >= rowArea ? existing.box : row.box;
      const inner = existingArea >= rowArea ? row.box : existing.box;
      return overlap(existing.box,row.box) / Math.min(existingArea,rowArea) >= .80
        && centerInside(inner,container);
    });
    if (!duplicate) kept.push(row);
  }
  return kept;
}

export async function detectPeople(image: Rgb, run: Run) {
  const scale = 416 / Math.max(image.width, image.height);
  const w = Math.max(1, roundEven(image.width*scale)), h = Math.max(1, roundEven(image.height*scale));
  const dx = Math.floor((416-w)/2), dy = Math.floor((416-h)/2);
  const input = tensor(pad(resize(image,w,h),416,416,dx,dy),'nanodet');
  const outputs = Object.values(await run('nanodet', input, [1,3,416,416]));
  const candidates: Person[] = [];
  for (const stride of [8,16,32]) {
    const width = 416/stride, count = width*width;
    const scores = outputs.find(t => t.dims[1] === count && t.dims[2] === 80)?.data;
    const distances = outputs.find(t => t.dims[1] === count && t.dims[2] === 32)?.data;
    if (!scores || !distances) throw new Error('NanoDet çıktı boyutları değişmiş.');
    for (let i=0;i<count;i++) {
      const score = scores[i*80];
      if (!(score >= .45 && score <= 1)) continue;
      let person = true;
      for (let j=1;j<80;j++) if (scores[i*80+j] > score) person=false;
      if (!person) continue;
      const sides = Array.from({length:4}, (_,side) => {
        const values = distances.subarray(i*32+side*8,i*32+(side+1)*8);
        const max = Math.max(...values);
        let sum=0, weighted=0;
        values.forEach((value,k) => {const e = Math.exp(value-max); sum+=e; weighted+=e*k;});
        return stride*weighted/sum;
      });
      const x = i%width*stride+(stride-1)/2, y = Math.floor(i/width)*stride+(stride-1)/2;
      const box: Box = [Math.max(0,Math.floor((x-sides[0]-dx)*image.width/w)),
        Math.max(0,Math.floor((y-sides[1]-dy)*image.height/h)),
        Math.min(image.width,Math.ceil((x+sides[2]-dx)*image.width/w)),
        Math.min(image.height,Math.ceil((y+sides[3]-dy)*image.height/h))];
      if (box.every(Number.isFinite) && Math.min(box[2]-box[0],box[3]-box[1]) >= 8) candidates.push({ box, score });
    }
  }
  const coordinates = (a: Person,b: Person) => {
    for (let i=0;i<4;i++) if (a.box[i] !== b.box[i]) return a.box[i]-b.box[i];
    return 0;
  };
  const kept = removeNestedPersonDuplicates(
    nms(candidates.sort(coordinates), candidates.length, .60, row => row.box),
  );
  if (kept.length > 32) throw new Error('En fazla 32 kişi analiz edilebilir.');
  return kept.sort((a,b) => a.box[0]-b.box[0] || a.box[1]-b.box[1] || b.score-a.score);
}

function fits(face: Face, box: Box) {
  return centerInside(face.box,box)
    && face.points.every(([x,y]) => x >= box[0] && x < box[2] && y >= box[1] && y < box[3]);
}

export async function detectFaces(image: Rgb, box: Box, run: Run): Promise<Face[]> {
  const rgb = crop(image,box);
  const scale = Math.min(4,640/Math.max(rgb.width,rgb.height),Math.max(1,320/Math.min(rgb.width,rgb.height)));
  const w = Math.max(1,roundEven(rgb.width*scale)), h = Math.max(1,roundEven(rgb.height*scale));
  const width = Math.ceil(w/32)*32, height = Math.ceil(h/32)*32;
  const input = tensor(pad(resize(rgb,w,h,false),width,height,0,0),'yunet');
  const outputs = await run('yunet_dynamic',input,[1,3,height,width]);
  const faces: Face[] = [];
  for (const stride of [8,16,32]) {
    const cls = outputs[`cls_${stride}`]?.data, obj = outputs[`obj_${stride}`]?.data;
    const bounds = outputs[`bbox_${stride}`]?.data, kps = outputs[`kps_${stride}`]?.data;
    const cols = width/stride, count = cols*height/stride;
    if (cls?.length !== count || obj?.length !== count || bounds?.length !== count*4 || kps?.length !== count*10) {
      throw new Error('YuNet çıktı boyutları değişmiş.');
    }
    for (let i=0;i<count;i++) {
      const score = Math.sqrt(Math.max(0,Math.min(1,cls[i]))*Math.max(0,Math.min(1,obj[i])));
      if (!(score>=.8)) continue;
      const x = i%cols, y = Math.floor(i/cols);
      const bw = Math.exp(bounds[i*4+2])*stride, bh = Math.exp(bounds[i*4+3])*stride;
      const l = (x+bounds[i*4])*stride-bw/2, t = (y+bounds[i*4+1])*stride-bh/2;
      const points: Point[] = Array.from({length:5}, (_,j) => [
        (x+kps[i*10+j*2])*stride,(y+kps[i*10+j*2+1])*stride,
      ]);
      const candidate: Box = [l,t,l+bw,t+bh];
      if ([...candidate,...points.flat()].every(Number.isFinite)) faces.push({box:candidate,points,score});
    }
  }
  const kept = faces.length > 1 ? nms(faces.filter(f => f.score>.8),5000,.3, f => {
    const [l,t,r,b]=f.box, x=Math.trunc(l), y=Math.trunc(t);
    return [x,y,x+Math.trunc(r-l),y+Math.trunc(b-t)];
  }) : faces;
  const x = (value: number) => box[0]+value*rgb.width/w, y = (value: number) => box[1]+value*rgb.height/h;
  return kept.map((face): Face => ({ score:face.score,
    box:[x(face.box[0]),y(face.box[1]),x(face.box[2]),y(face.box[3])],
    points:face.points.map(([u,v]) => [x(u),y(v)]),
  })).filter(face => Math.min(face.box[2]-face.box[0],face.box[3]-face.box[1])>=12 && centerInside(face.box,box));
}

export function associateFaces(people: Person[], observations: Face[][]) {
  const representatives: Face[] = [];
  const observed = people.map(() => new Map<number,Face>());
  const byScore = observations.flatMap((faces,index) => faces.map(face => ({face,index})))
    .sort((a,b) => b.face.score-a.face.score);
  for (const {face,index} of byScore) {
    let best = -1, score = .5;
    representatives.forEach((other,i) => {
      const metric = iou(other.box,face.box);
      if (metric >= score && (best === -1 || metric > score)) { best=i; score=metric; }
    });
    if (best === -1) { best=representatives.length; representatives.push(face); }
    if (!observed[index].has(best)) observed[index].set(best,face);
  }
  const plausible = people.map((person,i) => representatives.flatMap((face,j) =>
    fits(observed[i].get(j) ?? face,person.box) ? [j]:[]));
  const kept: number[] = [];
  const ordered = people.map((_,i)=>i).sort((a,b)=>people[b].score-people[a].score || a-b);
  for (const i of ordered) {
    const [id] = plausible[i], face = observed[i].get(id);
    const duplicate = face && plausible[i].length===1 && observed[i].size===1 && kept.some(j => {
      const a=people[i].box,b=people[j].box, other=observed[j].get(id);
      return other && plausible[j].length===1 && plausible[j][0]===id && observed[j].size===1
        && overlap(a,b)*2>Math.max(area(a),area(b)) && centerInside(a,b) && centerInside(b,a)
        && fits(face,a) && fits(face,b) && fits(other,a) && fits(other,b);
    });
    if (!duplicate) kept.push(i);
  }
  return {faceCount:representatives.length, people:kept.sort((a,b)=>a-b).map(i => {
    const [id]=plausible[i];
    const face=plausible[i].length===1 && !kept.some(j=>i!==j && plausible[j].includes(id)) ? observed[i].get(id) : undefined;
    return { ...people[i], face, faceStatus:face ? 'accepted' as const
      : plausible[i].length || observed[i].size ? 'ambiguous_owner' as const : 'no_face' as const };
  })};
}
