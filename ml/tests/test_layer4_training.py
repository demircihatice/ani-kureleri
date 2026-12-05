"""Synthetic A27 contracts; no real dataset, pretrained download or training run."""
from dataclasses import asdict
import json
from types import SimpleNamespace

import pytest
import torch
from torch import nn
from torch.utils.data import Dataset

from ani_kureleri_ml import train_layer4 as layer4
from ani_kureleri_ml.clean_dataset import load_clean_manifest
from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.metrics import classification_metrics
from ani_kureleri_ml.train_context import make_train_val_loader, run_train_val_epoch


@pytest.mark.parametrize('changes',[{'layer4_learning_rate':.001},{'learning_rate':.01},
    {'seed':7},{'batch_size':16},{'epochs':10},{'class_weighting':'effective_number'},
    {'model_mode':'person_context'},{'freeze_backbone':False},{'pretrained':False},
    {'patience':4},{'num_workers':1}])
def test_a27_fixed_policy(changes):
    with pytest.raises(ValueError):
        layer4.A27Config(**changes)


def test_layer4_gradients_bn_and_update_invariants():
    torch.manual_seed(7)
    model=layer4.Layer4ResNet18(pretrained=False)
    model.train()
    names=layer4.verify_freezing(model)
    assert any(n.startswith('backbone.layer4.') for n in names)
    assert all(n.startswith(('backbone.layer4.','head.')) for n in names)
    assert all(not m.training for m in model.modules() if isinstance(m,nn.BatchNorm2d))
    optimizer=layer4.make_layer4_optimizer(model,layer4.A27Config())
    assert [g['lr'] for g in optimizer.param_groups]==[.001,.0001]
    assert all(g['weight_decay']==.0001 for g in optimizer.param_groups)
    params=[id(p) for g in optimizer.param_groups for p in g['params']]
    assert len(params)==len(set(params))
    assert set(params)=={id(p) for p in model.parameters() if p.requires_grad}
    assert set(id(p) for p in optimizer.param_groups[0]['params'])=={id(p) for p in model.head.parameters()}
    before=layer4.state_hashes(model)
    # Single synthetic gradient/update contract, not a real training experiment.
    nn.CrossEntropyLoss()(model(torch.randn(2,3,224,224)),torch.tensor([0,1])).backward()
    for name,p in model.named_parameters():
        if name in names:
            assert p.grad is not None and torch.isfinite(p.grad).all() and p.grad.abs().any()
        else:
            assert p.grad is None
    optimizer.step()
    assert layer4.verify_changes(model,before)['layer4_changed']
    model.eval();model.train()
    assert all(not m.training for m in model.modules() if isinstance(m,nn.BatchNorm2d))
    with torch.no_grad():
        model.backbone.bn1.running_mean.add_(1)
    with pytest.raises(ValueError,match='BatchNorm'):
        layer4.verify_changes(model,before)


class ProbeFixture(Dataset):
    split='train'
    def __len__(self): return 2
    def __getitem__(self,index):
        return {'person':torch.rand(3,224,224),'label':index,'split':self.split}


def test_probe_restores_rng_generator_weights_and_no_step():
    from ani_kureleri_ml.training_protocol import seed_everything
    seed_everything(42)
    model=layer4.Layer4ResNet18(pretrained=False)
    loader=make_train_val_loader(ProbeFixture(),layer4.A27Config())
    state=torch.get_rng_state().clone()
    generator=loader.generator.get_state().clone()
    hashes=layer4.state_hashes(model)
    result=layer4.gradient_probe(model,loader,nn.CrossEntropyLoss(),'cpu')
    assert result['passed'] and result['optimizer_steps']==0
    assert torch.equal(state,torch.get_rng_state())
    assert torch.equal(generator,loader.generator.get_state())
    assert hashes==layer4.state_hashes(model)
    assert all(p.grad is None for p in model.parameters())


def test_filtered_manifest_skips_test_before_path_or_annotation_parsing(tmp_path):
    folder=tmp_path/'emotic'/'mscoco';folder.mkdir(parents=True)
    (folder/'a.jpg').write_bytes(b'fixture')
    row={'split':'val','label':'shame','image_path':'emotic/mscoco/a.jpg',
         'image_hash':'a'*64,'bbox':[0,0,2,2],'cleaned_bbox':[0,0,2,2],
         'image_size':[2,2],'source':'mscoco','sample_id':'val:1:0'}
    manifest=tmp_path/'manifest.jsonl'
    manifest.write_text(json.dumps({'split':'test','image_path':'DO_NOT_RESOLVE'})+'\n'+json.dumps(row))
    records=load_clean_manifest(tmp_path,manifest,splits=('train','val'))
    assert len(records)==1 and records[0].split=='val'
    with pytest.raises(ValueError):
        make_train_val_loader(SimpleNamespace(split='test'),layer4.A27Config())
    with pytest.raises(ValueError):
        run_train_val_epoch(None,SimpleNamespace(dataset=SimpleNamespace(split='test')),None,'cpu',model_mode='person')


def test_aggregate_sample_std_and_recall_and_paired_deltas():
    results=[];baseline={'seeds':{},'aggregate':{'macro_f1':{'mean':.1}}}
    for seed,predictions in zip(layer4.SEEDS,([2]*7,list(range(7)),[0]*7)):
        metrics=classification_metrics(range(7),predictions)
        result={'seed':seed,'best_epoch':2,'best_validation':metrics,
                'best_train':{'macro_f1':.7},'train_val_macro_f1_gap':.7-metrics['macro_f1']}
        results.append(result)
        baseline['seeds'][str(seed)]={k:0. for k in ('macro_f1','balanced_accuracy','accuracy','gap')}
    aggregated=layer4.aggregate_results(results,baseline)
    import statistics
    values=[r['best_validation']['macro_f1'] for r in results]
    assert aggregated['aggregate']['macro_f1']['std']==pytest.approx(statistics.stdev(values))
    assert aggregated['delta_macro_f1_mean']==pytest.approx(statistics.mean(values)-.1)
    recalls=[r['best_validation']['per_class']['shame']['recall'] for r in results]
    assert aggregated['per_class_recall']['shame']['std']==pytest.approx(statistics.stdev(recalls))
    assert not aggregated['test_loader_created'] and aggregated['test_evaluations']==0


def test_a27_orchestrates_all_three_from_fresh_config(tmp_path,monkeypatch):
    root=tmp_path/'dataset';(root/'Annotations').mkdir(parents=True)
    (root/'Annotations/Annotations.mat').write_bytes(b'fixture')
    manifest=tmp_path/'manifest';manifest.write_text('fixture')
    baseline=tmp_path/'A25';baseline.mkdir();(baseline/'aggregate.json').write_text('{}')
    called=[]
    def fake_seed(root,manifest,audit,baseline,output,config,**kwargs):
        called.append((config.seed,asdict(config),kwargs['resume']))
        return {'seed':config.seed}
    monkeypatch.setattr(layer4,'run_seed',fake_seed)
    monkeypatch.setattr(layer4,'aggregate_results',lambda rows,baseline:{'seeds':[r['seed'] for r in rows]})
    monkeypatch.setattr(layer4,'finalize_output',lambda *args:None)
    result=layer4.run_all(root,manifest,tmp_path/'audit',baseline,tmp_path/'A27')
    assert result['seeds']==[42,123,2026]
    assert all(not resume for _,_,resume in called)
    assert all(config['pretrained'] for _,config,_ in called)


def test_completed_report_and_confusions_without_dataset_or_model(tmp_path,monkeypatch):
    from ani_kureleri_ml.train import write_json
    from ani_kureleri_ml.dataset_audit import image_sha256
    output=tmp_path/'ml/artifacts/A27';output.mkdir(parents=True)
    baseline=tmp_path/'A25';baseline.mkdir()
    metrics=classification_metrics(range(7),range(7)) | {'loss':.5}
    changes={key:True for key in ('layer4_changed','head_changed','frozen_layers_unchanged','batchnorm_unchanged')}
    rows=[]
    for seed in layer4.SEEDS:
        directory=output/f'seed_{seed}';directory.mkdir()
        (directory/'best_model.pt').write_bytes(b'fixture checkpoint, not loaded')
        ref=baseline/f'seed_{seed}';ref.mkdir();write_json(ref/'final_validation.json',metrics)
        result={'seed':seed,'best_epoch':1,'epochs_completed':6,'best_train':metrics,'best_validation':metrics,
            'train_val_macro_f1_gap':0.,'inputs_unchanged':True,'changes':changes,
            'test_evaluations':0,'test_loader_created':False,'checkpoint_sha256':image_sha256(directory/'best_model.pt'),
            'manifest_sha256':'manifest','annotation_sha256':'annotation'}
        write_json(directory/'result.json',result)
        rows.append(result)
    ref_aggregate=layer4.aggregate_seeds([{'seed':r['seed'],'macro_f1':1.,'accuracy':1.,
        'balanced_accuracy':1.,'per_class':metrics['per_class'],'gap':0.} for r in rows])
    write_json(baseline/'aggregate.json',ref_aggregate)
    write_json(output/'config.json',{'baseline_aggregate_sha256':image_sha256(baseline/'aggregate.json'),
        'manifest_sha256':'manifest','annotation_sha256':'annotation'})
    monkeypatch.setattr(layer4,'Layer4ResNet18',lambda **kwargs:pytest.fail('No model during finalization'))
    result=layer4.finalize_output(output,baseline)
    assert result['minority_to_joy']['42']['shame']['joy_count']==0
    assert (tmp_path/'ml/reports/A27.md').exists()
    assert (output/'seed_42/validation_confusion_normalized.json').exists()
    bad=json.loads((output/'seed_42/result.json').read_text())
    bad['test_loader_created']=True;write_json(output/'seed_42/result.json',bad)
    with pytest.raises(ValueError,match='provenance'):
        layer4.finalize_output(output,baseline)
