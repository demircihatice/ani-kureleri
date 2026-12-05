"""A29: one seeded balanced-sampling run, using only train and validation."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

import torch
from torch.utils.data import DataLoader, WeightedRandomSampler

from .clean_dataset import CleanManifestDataset, load_clean_manifest
from .config import TrainingConfig
from .dataset_audit import image_sha256
from .emotions import EMOTION_CLASSES
from .train import (BestValidation, capture_training_state, load_checkpoint,
                    make_optimizer, make_split_loader, restore_training_state, run_epoch,
                    save_checkpoint, save_confusion, verify_pretrained, write_json)
from .training_protocol import make_model, seed_everything
from .validation_errors import state_digest


def balanced_loader(dataset):
    if dataset.split != 'train':
        raise ValueError('Balanced sampling requires the train split.')
    counts = dataset.class_counts
    generator = torch.Generator().manual_seed(42)
    sampler = WeightedRandomSampler([1 / counts[row.label] for row in dataset.records],
                                    len(dataset), replacement=True, generator=generator)
    return DataLoader(dataset, batch_size=32, sampler=sampler, generator=generator)


def report(output, result):
    val, baseline = result['validation'], result['baseline']
    fmt = lambda value: f'{value:.6f}'
    lines = ['# A29 — Balanced Sampling', '',
        'Seed 42, Person-only ResNet18, ImageNet başlangıcı, frozen backbone ve BatchNorm.',
        'Batch 32, AdamW lr 0.001, weight decay 0.0001, en çok 10 epoch, patience 3 ve min delta 0.0001.',
        'Train sampler her sınıfa eşit toplam ağırlık verir; cross entropy ağırlıksızdır.',
        'A20 train/validation: 6366/2106. Test split kullanılmadı.', '',
        f"En iyi epoch {result['best_epoch']}. Tamamlanan epoch {result['epochs']}.", '',
        '| Metrik | A22 seed 42 | A29 seed 42 |', '|---|---:|---:|']
    for metric in ('accuracy','macro_f1','balanced_accuracy'):
        lines.append(f'| {metric} | {fmt(baseline[metric])} | {fmt(val[metric])} |')
    delta = val['macro_f1'] - baseline['macro_f1']
    lines += ['', f'A25 validation Macro-F1: 0.189685 ± 0.003603.',
              f'A22’ye göre Macro-F1 farkı {delta:+.6f}. Tek seed sonucu, seed tutarlılığını ölçmez.',
              f"Train Macro-F1 {fmt(result['train']['macro_f1'])}. Train–validation farkı {fmt(result['gap'])}. Train metriği örneklenen dağılım üzerindedir.",
              '', '| Sınıf | A22 P / R / F1 | A29 P / R / F1 | A22 → joy | A29 → joy |',
              '|---|---|---|---:|---:|']
    for i, label in enumerate(EMOTION_CLASSES):
        scores = [' / '.join(fmt(m['per_class'][label][k]) for k in ('precision','recall','f1')) for m in (baseline,val)]
        confusion = [f"{m['confusion_matrix'][i][2]}/{m['per_class'][label]['support']} ({m['confusion_matrix'][i][2]/m['per_class'][label]['support']:.1%})" for m in (baseline,val)]
        lines.append('| ' + ' | '.join([label,*scores,*confusion])+' |')
    lines += ['', 'Shame ve anger sonuçları yukarıdaki sınıf satırlarındadır.', '',
              '### Her epoch’ta gerçekten çekilen train örnekleri', '',
              '| Epoch | ' + ' | '.join(EMOTION_CLASSES) + ' |', '|---|' + '---:|'*7]
    for row in result['history']:
        lines.append(f"| {row['epoch']} | " + ' | '.join(str(row['draws'][c]) for c in EMOTION_CLASSES) + ' |')
    lines += ['', 'Karşılaştırma aracı ve mobil kullanım adımları için ML README’ye bakın.',
              'A22 dağıtım modeli olarak kaldı. Deney seed 42 ile sona erdi.', '']
    (output.parents[1]/'reports/A29.md').write_text('\n'.join(lines), encoding='utf-8')


def run(root, manifest, output):
    output = output.resolve()
    if output.is_relative_to(root.resolve()) or output.name != 'A29':
        raise ValueError('Use the separate A29 artifact folder.')
    config = TrainingConfig(batch_size=32, epochs=10, pretrained=True, class_weighting='none')
    seed_everything(42)
    torch.set_num_threads(4)
    device = torch.device('cpu')
    reference_dir = output.parent/'A22'
    reference = json.loads((reference_dir/'config.json').read_text(encoding='utf-8'))
    baseline = json.loads((reference_dir/'final_validation.json').read_text(encoding='utf-8'))
    annotation = root/'Annotations/Annotations.mat'
    hashes = {'manifest_sha256':image_sha256(manifest), 'annotation_sha256':image_sha256(annotation)}
    if any(reference[k] != v for k,v in hashes.items()):
        raise ValueError('A22 and A29 dataset hashes differ.')
    records = load_clean_manifest(root, manifest, splits=('train','val'))
    train, val = [CleanManifestDataset(root, manifest, split, _records=records) for split in ('train','val')]
    if (len(train),len(val)) != (6366,2106):
        raise ValueError('Unexpected train/validation counts.')
    cache = Path(reference['pretrained']['cache_path'])
    if image_sha256(cache) != reference['pretrained']['sha256']:
        raise ValueError('ImageNet cache mismatch.')
    torch.hub.set_dir(str(cache.parent.parent))
    model = make_model(config)
    pretrained = verify_pretrained(model)
    backbone = state_digest(model.backbone)
    model.to(device)
    loaders = balanced_loader(train), make_split_loader(val,config,'val')
    optimizer = make_optimizer(model,config)
    loss = torch.nn.CrossEntropyLoss()
    snapshot = {'training':asdict(config), **hashes, 'pretrained':pretrained,
                'experiment':'A29_balanced_seed42','patience':3,
                'sampler':'inverse_frequency_replacement','train_counts':train.class_counts,
                'test_loader_created':False}
    output.mkdir(exist_ok=True)
    if (output/'result.json').exists():
        raise ValueError('A29 seed 42 already finished.')
    config_path = output/'config.json'
    if config_path.exists() and json.loads(config_path.read_text(encoding='utf-8')) != snapshot:
        raise ValueError('A29 configuration changed.')
    write_json(config_path,snapshot)
    selection, history = BestValidation(3, .0001), []
    last = output/'last_model.pt'
    if last.exists():
        payload = load_checkpoint(last,model,device)
        if payload['config'] != snapshot or state_digest(model.backbone) != backbone:
            raise ValueError('Resume checkpoint mismatch.')
        selection,history = restore_training_state(payload,optimizer,*loaders)
        if history[-1]['best']:
            save_checkpoint(output/'best_model.pt',model,payload['epoch'],selection.best,snapshot)
    if selection.bad_epochs < 3:
        for epoch in range(len(history)+1,11):
            train_metrics = run_epoch(model,loaders[0],loss,device,optimizer=optimizer,name=f'epoch {epoch} train')
            val_metrics = run_epoch(model,loaders[1],loss,device,name=f'epoch {epoch} val')
            if state_digest(model.backbone) != backbone:
                raise ValueError('Frozen backbone or BatchNorm changed.')
            best, stop = selection.update(val_metrics['macro_f1'])
            history.append({'epoch':epoch,'train':train_metrics,'val':val_metrics,'best':best,
                'draws': {label:sum(row) for label,row in zip(EMOTION_CLASSES,train_metrics['confusion_matrix'])}})
            save_checkpoint(last,model,epoch,selection.best,snapshot,
                            training_state=capture_training_state(optimizer,selection,history,*loaders))
            if best:
                save_checkpoint(output/'best_model.pt',model,epoch,selection.best,snapshot)
            write_json(output/'history.json',history)
            print(f"epoch {epoch} validation Macro-F1 {val_metrics['macro_f1']:.6f}; best {selection.best:.6f}",flush=True)
            if stop:
                break
    checkpoint = output/'best_model.pt'
    payload = load_checkpoint(checkpoint,model,device)
    best = history[payload['epoch']-1]
    final = run_epoch(model,loaders[1],loss,device,name='best validation')
    if final['confusion_matrix'] != best['val']['confusion_matrix'] or state_digest(model.backbone) != backbone:
        raise ValueError('Best validation or frozen backbone mismatch.')
    if (image_sha256(manifest),image_sha256(annotation)) != tuple(hashes.values()):
        raise ValueError('Dataset inputs changed.')
    save_confusion(final, output/'validation_confusion','A29 best validation')
    write_json(output/'history.json',history)
    result = {'baseline':baseline,'validation':final,'train':best['train'],'best_epoch':best['epoch'],
              'epochs':len(history),'gap':best['train']['macro_f1']-final['macro_f1'],'history':history,
              'checkpoint_sha256':image_sha256(checkpoint),'test_evaluations':0}
    report(output,result)
    write_json(output/'result.json',result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ('root','manifest','output'):
        parser.add_argument('--'+argument,type=Path,required=True)
    run(**vars(parser.parse_args()))
