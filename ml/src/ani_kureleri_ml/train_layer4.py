"""A27 fixed three-seed layer4 fine-tuning, train/validation only."""
import argparse
from dataclasses import asdict, dataclass, replace
import hashlib
import json
from pathlib import Path
import time

import torch
from torch import nn
from torchvision.models import ResNet18_Weights

from .clean_dataset import CleanManifestDataset, load_clean_manifest
from .config import GoruntuAyarlari
from .dataset_audit import image_sha256
from .emotions import EMOTION_CLASSES
from .input_model import InputResNet18
from .train import (A22Config, BestValidation, assert_finite_state, capture_training_state,
    environment, load_checkpoint, restore_training_state, save_checkpoint, save_confusion,
    verify_pretrained, write_json)
from .train_context import available_ram_bytes, make_train_val_loader, run_train_val_epoch
from .train_seeds import SEEDS, aggregate_seeds, validate_inverse_loss
from .training_protocol import make_loss, seed_everything
from .validation_errors import save_confusion_images


@dataclass(frozen=True)
class A27Config(A22Config):
    experiment_name: str = "A27_person_layer4"
    layer4_learning_rate: float = 0.0001

    def __post_init__(self):
        super().__post_init__()
        expected = asdict(A22Config()) | {"seed": self.seed,
            "experiment_name": "A27_person_layer4", "layer4_learning_rate": .0001}
        if self.seed not in SEEDS or asdict(self) != expected:
            raise ValueError("A27 fixed A25 protocol + layer4 lr=0.0001 only.")


class Layer4ResNet18(InputResNet18):
    def __init__(self, *, pretrained=True):
        super().__init__(mode="person", weights=ResNet18_Weights.IMAGENET1K_V1 if pretrained else None,
                         freeze_backbone=True)
        for module in self.backbone.layer4.modules():
            if isinstance(module, nn.Conv2d):
                for parameter in module.parameters():
                    parameter.requires_grad_(True)
        self.train()

    def train(self, mode=True):
        super().train(mode)
        self.backbone.layer4.train(mode)
        for module in self.backbone.modules():
            if isinstance(module, nn.modules.batchnorm._BatchNorm):
                module.eval()
        return self


def expected_trainable(model):
    names = {f"backbone.layer4.{name}.{parameter}" for name, module in model.backbone.layer4.named_modules()
             if isinstance(module, nn.Conv2d) for parameter, _ in module.named_parameters(recurse=False)}
    return names | {f"head.{name}" for name, _ in model.head.named_parameters()}


def verify_freezing(model):
    expected = expected_trainable(model)
    if {name for name,p in model.named_parameters() if p.requires_grad} != expected:
        raise ValueError("A27 trainable set must be layer4 convolutions + head.")
    for module in model.backbone.modules():
        if isinstance(module, nn.modules.batchnorm._BatchNorm) and (
                module.training or any(p.requires_grad for p in module.parameters())):
            raise ValueError("A27 BatchNorm must be frozen/eval.")
    return sorted(expected)


def make_layer4_optimizer(model, config):
    verify_freezing(model)
    return torch.optim.AdamW([
        {"params": list(model.head.parameters()), "lr": config.learning_rate, "name": "head"},
        {"params": [p for p in model.backbone.layer4.parameters() if p.requires_grad],
         "lr": config.layer4_learning_rate, "name": "layer4"}], weight_decay=config.weight_decay)


def state_hashes(model):
    groups = {key: hashlib.sha256() for key in ("frozen", "batchnorm", "layer4_conv", "head")}
    bn_names = {f"backbone.{name}.{key}" for name,module in model.backbone.named_modules()
                if isinstance(module, nn.modules.batchnorm._BatchNorm) for key in module.state_dict()}
    trainable = expected_trainable(model)
    for name,value in model.state_dict().items():
        group = "batchnorm" if name in bn_names else "head" if name.startswith("head.") else (
            "layer4_conv" if name in trainable else "frozen")
        groups[group].update(name.encode())
        groups[group].update(value.detach().cpu().contiguous().numpy().tobytes())
    return {name: digest.hexdigest() for name,digest in groups.items()}


def verify_changes(model, before, *, require_changed=True):
    verify_freezing(model)
    after = state_hashes(model)
    if after["frozen"] != before["frozen"] or after["batchnorm"] != before["batchnorm"]:
        raise ValueError("A27 frozen layers / BatchNorm state changed.")
    if require_changed and (after["layer4_conv"] == before["layer4_conv"] or after["head"] == before["head"]):
        raise ValueError("A27 layer4/head did not change.")
    return {"initial_hashes":before, "final_hashes":after, "layer4_changed":after["layer4_conv"] != before["layer4_conv"],
            "head_changed":after["head"] != before["head"], "frozen_layers_unchanged":True, "batchnorm_unchanged":True}


def gradient_probe(model, loader, criterion, device):
    """Real batch forward/backward, no step; restore all RNG and loader state."""
    state = capture_training_state(make_layer4_optimizer(model, A27Config()), BestValidation(), [], loader, loader)
    before = state_hashes(model)
    try:
        model.train()
        batch = next(iter(loader))
        if set(batch["split"]) != {"train"}:
            raise ValueError("A27 probe accepts train only.")
        loss = criterion(model(batch["person"].to(device)), batch["label"].to(device))
        loss.backward()
        expected = set(verify_freezing(model))
        for name,p in model.named_parameters():
            if name in expected:
                if p.grad is None or not torch.isfinite(p.grad).all() or not p.grad.abs().any():
                    raise ValueError(f"Missing/nonfinite/zero gradient: {name}")
            elif p.grad is not None:
                raise ValueError(f"Frozen gradient: {name}")
        if state_hashes(model) != before:
            raise ValueError("Gradient probe changed state without optimizer step.")
        return {"passed":True, "batch_size":len(batch["label"]), "optimizer_steps":0,
                "nonzero_gradients":sorted(expected), "frozen_gradients_absent":True, "bn_unchanged":True}
    finally:
        model.zero_grad(set_to_none=True)
        # Reuse the established RNG restoration contract with a synthetic epoch marker.
        state["history"] = [{"epoch":1}]
        selection = BestValidation(); selection.update(0.)
        state["selection"] = asdict(selection)
        restore_training_state({"training_state":state,"epoch":1,"validation_macro_f1":0.},
                               make_layer4_optimizer(model,A27Config()), loader, loader)


def load_train_val_records(root, manifest):
    records = load_clean_manifest(root, manifest, splits=("train","val"))
    if {split:sum(r.split == split for r in records) for split in ("train","val")} != {"train":6366,"val":2106}:
        raise ValueError("A27 requires A20 6366 train / 2106 val.")
    return records


def run_seed(root, manifest, audit_path, baseline, output, config, *, resume=False, progress=print):
    root,manifest,output = Path(root).resolve(),Path(manifest).resolve(),Path(output).resolve()
    if output.is_relative_to(root) or (output.exists() and not resume):
        raise ValueError("A27 output must be new or explicit resume, outside dataset.")
    seed_everything(config.seed)
    torch.set_num_threads(config.cpu_threads)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    manifest_hash, annotation_hash = image_sha256(manifest),image_sha256(root/'Annotations/Annotations.mat')
    audit = json.loads(Path(audit_path).read_text(encoding='utf-8'))
    if audit['manifest_sha256'] != manifest_hash or audit['audit']['invalid_bbox'] or audit['audit']['cross_split_hash_groups']:
        raise ValueError("A20 audit failed.")
    records = load_train_val_records(root, manifest)
    datasets = [CleanManifestDataset(root,manifest,split,_records=records) for split in ('train','val')]
    loaders = [make_train_val_loader(data,config) for data in datasets]
    baseline = Path(baseline)
    baseline_config = json.loads((baseline/'config.json').read_text(encoding='utf-8'))
    if baseline_config['manifest_sha256'] != manifest_hash or baseline_config['annotation_sha256'] != annotation_hash:
        raise ValueError("A25 data provenance mismatch.")
    torch.hub.set_dir(str(output.parent.parent/'pretrained'))
    model = Layer4ResNet18(pretrained=True)
    provenance = verify_pretrained(model)
    before = state_hashes(model)
    model.to(device)
    criterion = make_loss(config,datasets[0].class_counts).to(device)
    weights_verified = validate_inverse_loss(criterion,datasets[0].class_counts)
    optimizer = make_layer4_optimizer(model,config)
    previous = json.loads((output/'config.json').read_text(encoding='utf-8')) if resume else None
    snapshot = {'experiment':config.experiment_name,'training':asdict(config),'seed':config.seed,
        'normalization':asdict(GoruntuAyarlari()),'environment':environment(device),
        'manifest_sha256':manifest_hash,'annotation_sha256':annotation_hash,'pretrained':provenance,
        'initial_hashes':before,'counts':{'train':6366,'val':2106},'class_names':list(EMOTION_CLASSES),
        'train_class_counts':datasets[0].class_counts,'class_weights':criterion.weight.cpu().tolist(),
        'class_weights_verified':weights_verified,'trainable_names':verify_freezing(model),
        'trainable_parameters':sum(p.numel() for p in model.parameters() if p.requires_grad),
        'optimizer_groups':[{'name':g['name'],'lr':g['lr'],'weight_decay':g['weight_decay']} for g in optimizer.param_groups],
        'initialization':'ImageNet IMAGENET1K_V1 + seed initialized head; no A22/A25 checkpoint load',
        'test_loader_created':False,'test_evaluations':0,'available_ram_bytes':available_ram_bytes()}
    if previous:
        for key in snapshot:
            if key != 'available_ram_bytes' and json.loads(json.dumps(snapshot[key])) != previous[key]:
                raise ValueError(f"A27 resume provenance mismatch: {key}")
        snapshot = previous
    output.mkdir(parents=True,exist_ok=resume)
    if not resume:
        write_json(output/'config.json',snapshot)
    if not resume or not (output/'last_model.pt').exists():
        if resume and (output/'history.json').exists():
            raise ValueError('A27 history exists without last checkpoint; inspect before recovery.')
        probe = gradient_probe(model,loaders[0],criterion,device)
        write_json(output/'gradient_verification.json',probe)
        progress(f"seed {config.seed}: gradient probe passed, batch={probe['batch_size']}, trainable={snapshot['trainable_parameters']}")
    selection,history = BestValidation(config.patience,config.min_delta),[]
    if resume and (output/'last_model.pt').exists():
        payload = load_checkpoint(output/'last_model.pt',model,device)
        if json.loads(json.dumps(payload['config'])) != snapshot:
            raise ValueError('A27 resume checkpoint config mismatch.')
        selection,history = restore_training_state(payload,optimizer,*loaders)
        verify_changes(model,before)
    start = time.monotonic()
    if selection.bad_epochs < config.patience:
        for epoch in range(len(history)+1,config.epochs+1):
            train = run_train_val_epoch(model,loaders[0],criterion,device,model_mode='person',optimizer=optimizer,
                progress=progress,name=f'seed {config.seed} epoch {epoch} train')
            val = run_train_val_epoch(model,loaders[1],criterion,device,model_mode='person',
                progress=progress,name=f'seed {config.seed} epoch {epoch} val')
            improved,stop = selection.update(val['macro_f1'])
            history.append({'epoch':epoch,'train':train,'val':val,'train_macro_f1':train['macro_f1'],
                'val_macro_f1':val['macro_f1'],'best_checkpoint_updated':improved,'patience_used':selection.bad_epochs})
            verify_changes(model,before)
            state = capture_training_state(optimizer,selection,history,*loaders)
            if improved:
                save_checkpoint(output/'best_model.pt',model,epoch,val['macro_f1'],snapshot,training_state=state)
            save_checkpoint(output/'last_model.pt',model,epoch,selection.best,snapshot,training_state=state)
            write_json(output/'history.json',history)
            progress(f"seed {config.seed} Epoch {epoch}: train F1={train['macro_f1']:.6f}, val F1={val['macro_f1']:.6f}, best={selection.best:.6f}, patience={selection.bad_epochs}/5")
            assert_finite_state(model)
            if stop:
                break
    payload = load_checkpoint(output/'best_model.pt',model,device)
    best = history[payload['epoch']-1]
    changes = verify_changes(model,before)
    val = run_train_val_epoch(model,loaders[1],criterion,device,model_mode='person',progress=progress,name='best validation')
    if val['confusion_matrix'] != best['val']['confusion_matrix'] or val['macro_f1'] != payload['validation_macro_f1']:
        raise ValueError('A27 best validation reproduction failed.')
    write_json(output/'final_validation.json',val)
    save_confusion(val,output/'validation_confusion',f'A27 seed {config.seed} validation')
    confusion = {'counts':val['confusion_matrix'], 'row_normalized_percentages':[
        [100*v/sum(row) if sum(row) else 0 for v in row] for row in val['confusion_matrix']]}
    write_json(output/'validation_confusion_normalized.json',confusion)
    save_confusion_images(confusion,output,config.seed)
    # Explicit conventional names requested for each seed directory.
    (output/f'seed_{config.seed}_confusion_normalized.png').replace(output/'validation_confusion_normalized.png')
    if image_sha256(manifest) != manifest_hash or image_sha256(root/'Annotations/Annotations.mat') != annotation_hash:
        raise ValueError('A27 inputs changed.')
    result = {'seed':config.seed,'best_epoch':payload['epoch'],'epochs_completed':len(history),
        'best_train':best['train'],'best_validation':val,'train_val_macro_f1_gap':best['train']['macro_f1']-val['macro_f1'],
        'changes':changes,'batch_size':config.batch_size,'elapsed_seconds_this_session':time.monotonic()-start,
        'checkpoint_sha256':image_sha256(output/'best_model.pt'),'manifest_sha256':manifest_hash,
        'annotation_sha256':annotation_hash,'inputs_unchanged':True,'test_loader_created':False,'test_evaluations':0}
    write_json(output/'result.json',result)
    return result


def aggregate_results(results, baseline):
    rows = [{'seed':r['seed'],'macro_f1':r['best_validation']['macro_f1'],
        'accuracy':r['best_validation']['accuracy'],'balanced_accuracy':r['best_validation']['balanced_accuracy'],
        'per_class':r['best_validation']['per_class'],'best_epoch':r['best_epoch'],
        'train_macro_f1':r['best_train']['macro_f1'],'gap':r['train_val_macro_f1_gap']} for r in results]
    result = aggregate_seeds(rows)
    import statistics
    result['per_class_recall'] = {c:{'mean':statistics.mean(r['per_class'][c]['recall'] for r in rows),
        'std':statistics.stdev(r['per_class'][c]['recall'] for r in rows)} for c in EMOTION_CLASSES}
    result['baseline'] = baseline['aggregate']
    result['delta_macro_f1_mean'] = result['aggregate']['macro_f1']['mean']-baseline['aggregate']['macro_f1']['mean']
    result['seed_deltas'] = {str(r['seed']):{m:r[m]-baseline['seeds'][str(r['seed'])][m]
        for m in ('macro_f1','balanced_accuracy','accuracy','gap')} for r in rows}
    return result


def run_all(root,manifest,audit,baseline,output,*,resume=False,progress=print):
    output,root,baseline = Path(output).resolve(),Path(root).resolve(),Path(baseline).resolve()
    if output.is_relative_to(root) or output.is_relative_to(baseline) or baseline.is_relative_to(output):
        raise ValueError('A27 output must be outside dataset and baseline.')
    descriptor = {'training':asdict(A27Config()),'seeds':list(SEEDS),'manifest_sha256':image_sha256(Path(manifest)),
        'annotation_sha256':image_sha256(root/'Annotations/Annotations.mat'),
        'baseline_aggregate_sha256':image_sha256(baseline/'aggregate.json')}
    if output.exists():
        if not resume or json.loads((output/'config.json').read_text(encoding='utf-8')) != descriptor:
            raise ValueError('A27 explicit matching resume required.')
    else:
        output.mkdir(parents=True)
        write_json(output/'config.json',descriptor)
    results=[]
    for seed in SEEDS:
        directory=output/f'seed_{seed}'
        if (directory/'result.json').exists():
            result=json.loads((directory/'result.json').read_text(encoding='utf-8'))
            if (result['seed']!=seed or result['test_loader_created'] or result['test_evaluations']
                    or result['checkpoint_sha256']!=image_sha256(directory/'best_model.pt')
                    or result['manifest_sha256']!=descriptor['manifest_sha256']
                    or result['annotation_sha256']!=descriptor['annotation_sha256']):
                raise ValueError('A27 completed seed provenance mismatch.')
            progress(f'seed {seed}: completed, not retrained.')
        else:
            result=run_seed(root,manifest,audit,baseline,directory,replace(A27Config(),seed=seed),
                resume=directory.exists(),progress=progress)
        results.append(result)
    aggregate=aggregate_results(results,json.loads((baseline/'aggregate.json').read_text(encoding='utf-8')))
    write_json(output/'aggregate.json',aggregate)
    finalize_output(output,baseline)
    progress('A27 all three seeds completed; no test evaluation.')
    return aggregate


def finalize_output(output,baseline):
    """Report completed runs only; never opens images or constructs a model/loader."""
    output,baseline=Path(output),Path(baseline)
    results=[json.loads((output/f'seed_{s}/result.json').read_text(encoding='utf-8')) for s in SEEDS]
    reference=json.loads((baseline/'aggregate.json').read_text(encoding='utf-8'))
    descriptor=json.loads((output/'config.json').read_text(encoding='utf-8'))
    if image_sha256(baseline/'aggregate.json')!=descriptor['baseline_aggregate_sha256']:
        raise ValueError('A25 baseline aggregate changed.')
    aggregate=aggregate_results(results,reference)
    comparisons={}
    for seed,result in zip(SEEDS,results):
        directory=output/f'seed_{seed}'
        if (result['seed']!=seed or result['test_evaluations'] or result['test_loader_created']
                or result['checkpoint_sha256']!=image_sha256(directory/'best_model.pt')
                or result['manifest_sha256']!=descriptor['manifest_sha256']
                or result['annotation_sha256']!=descriptor['annotation_sha256']
                or not result['inputs_unchanged'] or not all(result['changes'][key] for key in
                    ('layer4_changed','head_changed','frozen_layers_unchanged','batchnorm_unchanged'))):
            raise ValueError('A27 final report provenance mismatch.')
        old=json.loads((baseline/f'seed_{seed}/final_validation.json').read_text(encoding='utf-8'))
        val=result['best_validation']
        confusion={'counts':val['confusion_matrix'],'row_normalized_percentages':[
            [100*v/sum(row) if sum(row) else 0 for v in row] for row in val['confusion_matrix']]}
        write_json(directory/'validation_confusion_normalized.json',confusion)
        comparisons[str(seed)]={}
        for i,label in enumerate(EMOTION_CLASSES):
            if label=='joy': continue
            count=val['confusion_matrix'][i][2];old_count=old['confusion_matrix'][i][2]
            support=val['per_class'][label]['support']
            if support != old['per_class'][label]['support']:
                raise ValueError('A25/A27 validation supports differ.')
            comparisons[str(seed)][label]={'support':support,'baseline_joy_count':old_count,
                'joy_count':count,'baseline_joy_percentage':100*old_count/support,
                'joy_percentage':100*count/support,'delta_percentage_points':100*(count-old_count)/support}
    aggregate['minority_to_joy']=comparisons
    aggregate['changes']={str(r['seed']):r['changes'] for r in results}
    write_json(output/'aggregate.json',aggregate)
    lines=['# A27 RESULT — Controlled ResNet18 Layer4 Fine-Tuning','','## MODEL',
        '- Person-only ResNet18, ImageNet IMAGENET1K_V1; her seed yeni head ile ImageNet başlangıcından eğitildi.',
        '- Trainable: layer4 convolution parameters + classifier head. Conv1, layer1–3 ve tüm BN parametre/state frozen.',
        '- AdamW: head lr=0.001; layer4 lr=0.0001; weight decay=0.0001; batch=32.',
        '- A22/A25 train/val transformları ve inverse_sqrt ağırlıkları korundu. Max20, patience5, min_delta0.0001; seçim validation Macro-F1.',
        '- Gradient probe, trainable set ve BN/frozen hash kontrolleri uygulandı.',
        '', '## DATA','- Train: 6366; validation: 2106. Test dataset/loader/evaluation: **No**.',
        '- A20 manifest ve annotation hashleri değişmedi. Test satırları path/annotation parsing öncesinde atlandı.','']
    for seed,result in zip(SEEDS,results):
        lines += [f'## SEED {seed}',f"- Best epoch: {result['best_epoch']} / completed {result['epochs_completed']}",
            f"- Checkpoint SHA-256: `{result['checkpoint_sha256']}`",'',
            '| Split at best epoch | Loss | Accuracy | Macro-F1 | Balanced accuracy |',
            '|---|---:|---:|---:|---:|']
        for key in ('best_train','best_validation'):
            m=result[key]
            lines.append(f"| {key} | {m['loss']:.6f} | {m['accuracy']:.6f} | {m['macro_f1']:.6f} | {m['balanced_accuracy']:.6f} |")
        lines += ['',f"Train-val Macro-F1 gap: {result['train_val_macro_f1_gap']:.6f}; A25 gap: {reference['seeds'][str(seed)]['gap']:.6f}.",'',
            '| Class | Precision | Recall | F1 | Support |','|---|---:|---:|---:|---:|']
        for label in EMOTION_CLASSES:
            m=result['best_validation']['per_class'][label]
            lines.append(f"| {label} | {m['precision']:.6f} | {m['recall']:.6f} | {m['f1']:.6f} | {m['support']} |")
        lines += ['',f"Layer4 changed: {result['changes']['layer4_changed']}; frozen layers unchanged: {result['changes']['frozen_layers_unchanged']}; BN unchanged: {result['changes']['batchnorm_unchanged']}.",
            f"Raw/normalized confusion PNG ve JSON: `ml/artifacts/A27/seed_{seed}/validation_confusion*`.",'']
    lines += ['## AGGREGATE','','Std: sample standard deviation, ddof=1, n=3.','',
        '| Metric | Mean | Std | Min | Max |','|---|---:|---:|---:|---:|']
    for key,m in aggregate['aggregate'].items():
        lines.append(f"| {key} | {m['mean']:.6f} | {m['std']:.6f} | {m['min']:.6f} | {m['max']:.6f} |")
    lines += ['', '## PER-CLASS F1 / RECALL MEAN ± STD','',
        '| Class | F1 mean | F1 std | Recall mean | Recall std |','|---|---:|---:|---:|---:|']
    for label in EMOTION_CLASSES:
        f,r=aggregate['per_class_f1'][label],aggregate['per_class_recall'][label]
        lines.append(f"| {label} | {f['mean']:.6f} | {f['std']:.6f} | {r['mean']:.6f} | {r['std']:.6f} |")
    lines += ['', '## SHAME','', '| Seed | Support | Correct | Precision | Recall | F1 | Joy count | Joy % | A25 joy % |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for seed,result in zip(SEEDS,results):
        m=result['best_validation']['per_class']['shame'];c=comparisons[str(seed)]['shame']
        lines.append(f"| {seed} | {m['support']} | {result['best_validation']['confusion_matrix'][1][1]} | {m['precision']:.6f} | {m['recall']:.6f} | {m['f1']:.6f} | {c['joy_count']} | {c['joy_percentage']:.2f} | {c['baseline_joy_percentage']:.2f} |")
    lines += ['', '## A25 vs A27','', '| Seed | A25 Macro-F1 | A27 Macro-F1 | Delta | Gap delta |',
        '|---|---:|---:|---:|---:|']
    for seed in SEEDS:
        a,b=reference['seeds'][str(seed)],aggregate['seeds'][str(seed)]
        d=aggregate['seed_deltas'][str(seed)]
        lines.append(f"| {seed} | {a['macro_f1']:.6f} | {b['macro_f1']:.6f} | {d['macro_f1']:+.6f} | {d['gap']:+.6f} |")
    a,b=reference['aggregate']['macro_f1'],aggregate['aggregate']['macro_f1']
    lines += ['', f"A25: **{a['mean']:.6f} ± {a['std']:.6f}**. A27: **{b['mean']:.6f} ± {b['std']:.6f}**.",
        f"Delta mean: **{aggregate['delta_macro_f1_mean']:+.6f}**.",'',
        '### Minority → joy confusion','', '| Class | Seed | A25 count (%) | A27 count (%) | Delta pp |',
        '|---|---|---:|---:|---:|']
    for label in EMOTION_CLASSES:
        if label=='joy':continue
        for seed in SEEDS:
            c=comparisons[str(seed)][label]
            lines.append(f"| {label} | {seed} | {c['baseline_joy_count']} ({c['baseline_joy_percentage']:.2f}%) | {c['joy_count']} ({c['joy_percentage']:.2f}%) | {c['delta_percentage_points']:+.2f} |")
    deltas=[aggregate['seed_deltas'][str(s)]['macro_f1'] for s in SEEDS]
    if all(d>0 for d in deltas):
        verdict='Üç seedde de validation Macro-F1 arttı; yön bakımından tutarlı iyileşme gözlendi. Bu yalnız n=3 validation karşılaştırmasıdır, istatistiksel anlamlılık veya genel başarı kanıtı değildir.'
        next_step='A28 için ayrı ve önceden yazılmış bir validation protokolüyle confidence calibration / düşük güvenli kararların abstention analizi önerilir. Test seti bu kararlar için kullanılmamalı; yeni eğitim veya parametre araması otomatik başlatılmamalı.'
    elif all(d<=0 for d in deltas):
        verdict='Layer4 açılması hiçbir seedde validation Macro-F1 kazancı sağlamadı; A25 üzerinde iyileşme gösterilmedi.'
        next_step='A28 için eğitimden önce train-only annotation/örnek kapsamı ve görsel ayırt edilebilirlik incelemesi önerilir. Doğrulanmamış etiket düzeltmesi, yeni weighting veya mimari değişikliği otomatik uygulanmamalı.'
    else:
        verdict='Macro-F1 değişiminin yönü seedler arasında farklı; kararlı iyileşme olarak yorumlanamaz. Ortalama artmış olsa bile tek iyi seed üzerinden başarı kararı verilmez.'
        next_step='A28 için train-only öğrenme eğrisi ve azınlık örnek kapsamı incelemesi önerilir; yeni model deneyi öncesinde seed farkları ve overfitting değerlendirilmelidir. Test seti kapalı kalmalı.'
    lines += ['', '## Yorum ve A28 önerisi','',verdict,'',
        f"Balanced accuracy mean delta: {aggregate['aggregate']['balanced_accuracy']['mean']-reference['aggregate']['balanced_accuracy']['mean']:+.6f}.",
        'Joy confusion sayıları ve train-val gap değişimleri yukarıdaki tablolarda seed bazında gösterilir. Artan gap, train artışı ve validation durağanlığıyla birlikteyse increased overfitting ile uyumludur; tek başına nedensel kanıt değildir.',
        'Düşük support ve tekrar kullanılan validation seti yorumun sınırlarıdır. Donmuş özelliklerin etkisi yalnız bu kontrollü protokol için değerlendirilir; veri dengesizliği ve görsel belirsizlik dışlanmış olmaz.',
        '',next_step,
        '', '## Checks','- Eğitim üç seed için gerçekten yapıldı; A25 checkpoint reuse yok.',
        '- Test evaluation: No. Original EMOTIC changed: No.',
        '- Dataset/checkpointler ignore kapsamında; Git staging/push yapılmadı.',
        '- A28 başlatılmadı.','']
    report=output.parents[1]/'reports/A27.md'
    report.parent.mkdir(parents=True,exist_ok=True)
    report.write_text('\n'.join(lines),encoding='utf-8')
    return aggregate


def main(argv=None):
    parser=argparse.ArgumentParser(description='A27 fixed layer4 experiment: no test evaluation')
    for key in ('root','manifest','audit','baseline','output-dir'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args(argv)
    def log(message):
        print(message,flush=True)
        if args.output_dir.is_dir():
            with (args.output_dir/'progress.log').open('a',encoding='utf-8') as stream:
                stream.write(message+'\n')
    run_all(args.root,args.manifest,args.audit,args.baseline,args.output_dir,resume=args.resume,progress=log)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
