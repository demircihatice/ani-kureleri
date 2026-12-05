import type { ModelDuyguKodu } from '../constants/duyguSunumu';
import type { EdgeAnalysis, Prediction } from './edgeAnalysis';

export function suggestedEmotions(prediction: Prediction): ModelDuyguKodu[] {
  return [...new Set(prediction.decision.suggestions.flatMap(({ appEmotion }) =>
    appEmotion ? [appEmotion] : [],
  ))].slice(0, 2);
}

export function photoEmotionTarget(targets: EdgeAnalysis['targets']) {
  type Evidence = { count: number; score: number; strongest: EdgeAnalysis['targets'][number] };
  const votes = new Map<string, Evidence>();
  const rankingOnly = targets.some(({prediction})=>prediction.modelVersion === 'emotieff-seed42+a22');
  for (const target of targets) {
    if (target.prediction.analysisType !== 'person') continue;
    const first = target.prediction.topTwo[0];
    const emotion = first.emotion;
    const score = rankingOnly ? 0 : first.score;
    const vote = votes.get(emotion);
    if (!vote) {
      votes.set(emotion, { count: 1, score, strongest: target });
      continue;
    }
    vote.count++;
    vote.score += score;
    if (score > vote.strongest.prediction.topTwo[0].score) vote.strongest = target;
  }
  const [dominant] = [...votes.values()].sort((a, b) => b.count - a.count || b.score - a.score);
  return dominant?.strongest ?? targets.find(target => target.prediction.analysisType === 'scene');
}
