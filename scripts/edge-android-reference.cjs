const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const fs = require('node:fs/promises');
const path = require('node:path');
const { uiOrtami } = require('../tests/ui-harness.cjs');
const { analyzeEdge } = uiOrtami({}, { performance }).yukle('lib/edgeAnalysis');

// Registered before measurement. Differences in bilinear rasterization can affect scores.
const MAX_SCORE_GAP = 0.005;

async function main() {
  const a22Only = process.argv.includes('--a22-only');
  const photos = process.argv.slice(2).filter(arg => arg !== '--a22-only');
  if (!photos.length) throw new Error('Specify local parity photos.');
  const python = path.resolve('ml/.venv/Scripts/python.exe');
  const bridge = spawn(python, ['-u', '-m', 'ani_kureleri_ml.edge_android_reference'], {
    stdio: ['pipe', 'pipe', 'inherit'], env: {
      ...process.env,
      PYTHONPATH: ['ml/artifacts/A30/runtime', 'ml/artifacts/A30/detector/runtime', process.env.PYTHONPATH]
        .filter(Boolean).join(path.delimiter),
    },
  });
  const replies = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
  async function ask(data) {
    bridge.stdin.write(JSON.stringify(data) + '\n');
    const line = await replies.next();
    if (line.done) throw new Error('Desktop CPU bridge exited before producing a result.');
    const value = JSON.parse(line.value);
    if (value.error) throw new Error(value.error);
    return value;
  }
  const run = async (graph, tensor, shape) => {
    const data = Buffer.from(tensor.buffer, tensor.byteOffset, tensor.byteLength).toString('base64');
    const values = await ask({ graph, tensor: data, shape });
    return Object.fromEntries(Object.entries(values).map(([name, value])=>{
      const buffer = Buffer.from(value.data, 'base64');
      const data = new Float32Array(buffer.buffer, buffer.byteOffset, buffer.byteLength/4);
      return [name,{data,dims:value.dims}];
    }));
  };
  const rows = [];
  try {
    for (const photo of photos) {
      const data = await ask({ photo, a22_only: a22Only });
      const result = await analyzeEdge({ width: data.width, height: data.height,
        pixels: Buffer.from(data.rgb,'base64') }, run, !a22Only);
      const reference = data.reference;
      const routes = reference.targets.map(x=>x.prediction.model_version);
      const routesMatch = routes.join()===result.targets.map(x=>x.prediction.modelVersion).join();
      const targets = result.targets.map(target=>{
        const old = reference.targets.find(x=>x.target_id===target.id);
        if (!old) return {id:target.id,matched:false};
        const actual=target.prediction, expected=old.prediction;
        const differences=actual.originalScores.map(x=>Math.abs(x.score-expected.original_scores[x.emotion]));
        const maxAbs=Math.max(...differences);
        const topTwo=actual.topTwo.map(x=>x.emotion).join()===expected.top_two.map(x=>x.emotion).join();
        const uncertainty=actual.decision.reasons.join()===expected.decision.reasons.join();
        return {id:target.id,maxAbs,meanAbs:differences.reduce((a,b)=>a+b,0)/differences.length,topTwo,uncertainty,
          ranking:actual.topTwo,scoreGap:actual.scoreGap,reasons:actual.decision.reasons,
          ...(old.bbox && {referenceBox:old.bbox,mobileBox:target.box}),
          matched:maxAbs<=MAX_SCORE_GAP && topTwo && uncertainty};
      });
      const countsMatch = result.personCount===reference.person_count && result.faceCount===reference.face_count;
      rows.push({photo:path.basename(photo),routes,routesMatch,countsMatch,targets});
    }
  } finally {
    bridge.stdin.end();
  }
  const output = a22Only ? 'ml/artifacts/A32.2/desktop_a22_only_parity.json'
    : 'ml/artifacts/A32.2/desktop_typescript_parity.json';
  await fs.mkdir(path.dirname(output),{recursive:true});
  const passed = rows.every(row=>row.routesMatch && row.countsMatch && row.targets.every(target=>target.matched));
  await fs.writeFile(output,JSON.stringify({maxScoreGap:MAX_SCORE_GAP,passed,rows},null,2)+'\n');
  console.log(JSON.stringify({passed,rows}));
  if (!passed) process.exitCode=1;
}

main().catch(error=>{console.error(error);process.exitCode=1;});
