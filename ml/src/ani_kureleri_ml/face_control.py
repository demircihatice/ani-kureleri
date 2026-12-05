"""A30.2 frozen face features and ImageNet linear control, train/val only."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import time
from zipfile import ZipFile

import numpy as np
from PIL import Image
import torch
from torchvision import __version__ as torchvision_version
from torchvision.models import ResNet18_Weights, resnet18

from .config import TrainingConfig
from .emotions import EMOTION_CLASSES, CLASS_TO_INDEX
from .face_prepare import STATUSES, config_guard, peak_ram, sha
from .inference import A22_SHA256
from .metrics import classification_metrics
from .train import (BestValidation, capture_training_state, load_checkpoint, make_optimizer,
                    make_split_loader, restore_training_state, run_epoch, save_checkpoint,
                    save_confusion, write_json)
from .training_protocol import make_loss, seed_everything

IMAGENET_SHA="f37072fd47e89c5e827621c5baffa7500819f7896bbacec160b1a16c560e07ec"
LIBREFACE_SHA="83ffa44dcdb902361685aad01097f75582126e4e512e6925d763fe5a5f42cf75"
LIBREFACE_PACKAGE_SHA="d4bde57213078f4e0f3fda2029e2cd5a340beccfac90a2676686c7b625ac0a53"


class ImageNetEncoder:
    def __init__(self,path):
        if sha(path)!=IMAGENET_SHA:
            raise ValueError("Expected pinned official ImageNet ResNet18 weights")
        weights=ResNet18_Weights.IMAGENET1K_V1
        self.transform=weights.transforms()
        self.model=resnet18(weights=None)
        self.model.load_state_dict(torch.load(path,map_location="cpu",weights_only=True),strict=True)
        self.model.fc=torch.nn.Identity()
        self.model.eval().requires_grad_(False)
        self.config={"encoder":"ImageNet ResNet18 V1","weight_sha256":IMAGENET_SHA,
                     "resize":256,"center_crop":224,"interpolation":"bilinear","antialias":True,
                     "mean":self.transform.mean,"std":self.transform.std,
                     "torch":str(torch.__version__),"torchvision":torchvision_version}

    @torch.inference_mode()
    def encode(self,images):
        return self.model(torch.stack([self.transform(im) for im in images])).numpy()


class LibreFaceEncoder:
    """Same encoder interface. EMOTIC extraction requires a reviewed written grant."""
    def __init__(self,package,permission):
        if permission is None or not Path(permission).is_file():
            raise PermissionError("No local record of the LibreFace research permission")
        if sha(package)!=LIBREFACE_PACKAGE_SHA:
            raise ValueError("Expected the A30.1 LibreFace NuGet package")
        import onnx
        import onnxruntime as ort
        with ZipFile(package) as archive:
            weights=archive.read("contentFiles/any/any/LibreFace_FE.onnx")
        if hashlib.sha256(weights).hexdigest()!=LIBREFACE_SHA:
            raise ValueError("LibreFace model hash mismatch")
        model=onnx.load_model_from_string(weights)
        onnx.checker.check_model(model)
        source,output="image","onnx::Gemm_204"
        encoder=onnx.utils.Extractor(model).extract_model([source],[output])
        if any(n.op_type=="Gemm" for n in encoder.graph.node):
            raise ValueError("Unexpected classifier in LibreFace encoder")
        options=ort.SessionOptions()
        options.intra_op_num_threads=4
        options.inter_op_num_threads=1
        self.session=ort.InferenceSession(encoder.SerializeToString(),options,providers=["CPUExecutionProvider"])
        self.input,self.output=source,output
        if self.session.get_inputs()[0].shape != [1,3,224,224] or self.session.get_outputs()[0].shape != [1,512]:
            raise ValueError("LibreFace encoder input/output contract changed")
        self.mean=np.array([.485,.456,.406],dtype=np.float32)
        self.std=np.array([.229,.224,.225],dtype=np.float32)
        self.config={"encoder":"LibreFace WACV 2024 FER ResNet18","weight_sha256":LIBREFACE_SHA,
                     "aligned_rgb_size":224,"mean":self.mean.tolist(),"std":self.std.tolist(),
                     "permission_sha256":sha(permission),"onnxruntime":ort.__version__}

    def encode(self,images):
        batch=[]
        for image in images:
            if image.mode!="RGB" or image.size!=(224,224):
                raise ValueError("LibreFace expects aligned 224x224 RGB")
            array=np.asarray(image,dtype=np.float32)/255
            value=np.ascontiguousarray(((array-self.mean)/self.std).transpose(2,0,1)[None])
            batch.append(self.session.run([self.output],{self.input:value})[0])
        return np.concatenate(batch)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_feature(blob,expected,dimension=512):
    if len(blob)!=dimension*4 or digest(blob)!=expected:
        raise ValueError("Cached embedding corrupted")
    value=np.frombuffer(blob,dtype="<f4")
    if not np.isfinite(value).all():
        raise ValueError("Nonfinite embedding")
    return value


def accepted_identities(face_rows):
    return [(s,i,l,h) for i,s,l,status,h in face_rows if status=="accepted"]


def feature_cache(face_db, face_rows, encoder, output, face_provenance, *, dimension=512):
    identities=accepted_identities(face_rows)
    config=encoder.config | {"dimension":dimension,"dtype":"float32-le","augmentation":"none",
                            "face_provenance":face_provenance,
                            "sample_order_sha256":digest(json.dumps(identities).encode())}
    with closing(sqlite3.connect(output/"features.sqlite",timeout=1)) as db:
        config_guard(db,config)
        db.execute("""CREATE TABLE IF NOT EXISTS embeddings (
            split TEXT,id TEXT,label TEXT,crop_sha TEXT,feature BLOB,feature_sha TEXT,
            batch_seconds REAL,PRIMARY KEY(split,id))""")
        db.commit()
        existing={(s,i):(l,h,f,g) for s,i,l,h,f,g in db.execute(
            "SELECT split,id,label,crop_sha,feature,feature_sha FROM embeddings")}
        if set(existing)-{(s,i) for s,i,_,_ in identities}:
            raise ValueError("Unexpected cache IDs")
        for at in range(0,len(identities),32):
            if (output/"PAUSE").exists():
                print("PAUSED: completed feature batches retained",flush=True)
                return None
            pending,images=[],[]
            started=time.perf_counter()
            for s,i,l,h in identities[at:at+32]:
                blob=face_db.execute("SELECT crop FROM faces WHERE split=? AND sample_id=?",(s,i)).fetchone()[0]
                if blob is None or digest(blob)!=h:
                    raise ValueError(f"Aligned crop hash mismatch: {s}:{i}")
                if (s,i) in existing:
                    pl,ph,f,g=existing[s,i]
                    if (l,h)!=(pl,ph):
                        raise ValueError("Cached crop provenance differs")
                    verify_feature(f,g,dimension)
                    continue
                with Image.open(BytesIO(blob)) as image:
                    if image.mode!="RGB" or image.size!=(224,224):
                        raise ValueError("Invalid aligned crop")
                    images.append(image.copy())
                pending.append((s,i,l,h))
            if pending:
                values=encoder.encode(images)
                if values.shape!=(len(pending),dimension) or not np.isfinite(values).all():
                    raise ValueError("Encoder output contract failed")
                elapsed=(time.perf_counter()-started)/len(pending)
                records=[]
                for identity,value in zip(pending,values):
                    blob=value.astype("<f4").tobytes()
                    records.append((*identity,blob,digest(blob),elapsed))
                db.executemany("INSERT INTO embeddings VALUES (?,?,?,?,?,?,?)",records)
                db.commit()
            if at%512==0:
                print(f"features {min(at+32,len(identities))}/{len(identities)}",flush=True)
        return (db.execute("SELECT split,id,label,feature,feature_sha FROM embeddings ORDER BY split,id").fetchall(),
                config,db.execute("SELECT sum(batch_seconds) FROM embeddings").fetchone()[0])


class Features(torch.utils.data.Dataset):
    def __init__(self,rows,split,*,dimension=512):
        self.split=split
        self.ids=[i for s,i,_,_,_ in rows if s==split]
        self.labels=torch.tensor([CLASS_TO_INDEX[l] for s,_,l,_,_ in rows if s==split],dtype=torch.long)
        self.values=torch.from_numpy(np.stack([verify_feature(f,h,dimension) for s,_,_,f,h in rows if s==split]))

    def __len__(self):
        return len(self.ids)

    def __getitem__(self,index):
        return {"person":self.values[index],"label":self.labels[index],"split":self.split}


def a22_evaluation(face_rows,validation,guesses,artifacts,manifest_sha,*,log_probs=None,weights=None):
    if sha(artifacts/"A22/best_model.pt")!=A22_SHA256:
        raise ValueError("A22 checkpoint hash mismatch")
    source=artifacts/"A26"
    metadata=json.loads((source/"config.json").read_text(encoding="utf-8"))
    if (metadata["manifest_sha256"]!=manifest_sha or metadata["checkpoint_sha256"]["42"]!=A22_SHA256
            or metadata["split"]!="val"):
        raise ValueError("A26 seed 42 prediction provenance mismatch")
    saved=json.loads((source/"seed_42_predictions.json").read_text(encoding="utf-8"))
    a22={item["sample_id"]:(item["true_label"],item["prediction"]) for item in saved}
    labels={i:l for i,s,l,_,_ in face_rows if s=="val"}
    if len(a22)!=len(saved) or labels!={i:l for i,(l,_) in a22.items()}:
        raise ValueError("A22 and face validation IDs or labels differ")
    predicted=dict(zip(validation.ids,guesses.tolist(),strict=True))
    covered=[i for i in labels if i in predicted]
    missed=[i for i in labels if i not in predicted]
    accepted={i for i,s,_,status,_ in face_rows if s=="val" and status=="accepted"}
    if accepted!=set(covered) or not missed:
        raise ValueError("Coverage partition mismatch")

    def score(ids, classifier):
        return classification_metrics([CLASS_TO_INDEX[labels[i]] for i in ids],
                                      [classifier(i) for i in ids])

    def original(i):
        return CLASS_TO_INDEX[a22[i][1]]

    full=score(list(labels),original)
    baseline=json.loads((artifacts/"A22/final_validation.json").read_text(encoding="utf-8"))
    if full["confusion_matrix"]!=baseline["confusion_matrix"]:
        raise ValueError("A22 validation counts differ from reference")
    comparisons={"a22_face_subset":score(covered,original),"a22_fallback_subset":score(missed,original),
            "a22_full":full,"hybrid_full":score(list(labels),lambda i:predicted.get(i,original(i))),
            "covered":len(covered),"fallback":len(missed),
            "a22_source":"A26 seed 42 cached A22 predictions, exact IDs and full confusion checked"}
    if log_probs is not None:
        a22_probs={item["sample_id"]:item["probabilities"] for item in saved}
        miss_probs=torch.as_tensor([a22_probs[i] for i in missed],dtype=torch.float64)
        miss_labels=torch.tensor([CLASS_TO_INDEX[labels[i]] for i in missed])
        if (miss_probs.shape!=(len(missed),len(EMOTION_CLASSES)) or not torch.isfinite(miss_probs).all()
                or (miss_probs<0).any() or not torch.allclose(miss_probs.sum(1),torch.ones(len(missed),dtype=torch.float64))
                or miss_probs.argmax(1).tolist()!=[original(i) for i in missed]):
            raise ValueError("Invalid A22 fallback probabilities")
        mixed_log_probs=torch.cat([log_probs.double(),miss_probs.clamp_min(torch.finfo(torch.float32).tiny).log()])
        mixed_labels=torch.cat([validation.labels,miss_labels])
        comparisons["hybrid_full"]["loss"]=float(torch.nn.functional.nll_loss(
            mixed_log_probs,mixed_labels,weight=weights.double()))
    return comparisons


def fit_feature_head(output, snapshot, config, head, optimizer, loaders, loss):
    last,best=output/"last_model.pt",output/"best_model.pt"
    selection,history=BestValidation(snapshot["patience"],snapshot["min_delta"]),[]
    if last.exists():
        saved=load_checkpoint(last,head,"cpu")
        if snapshot!=saved["config"]:
            raise ValueError("Training resume provenance differs")
        selection,history=restore_training_state(saved,optimizer,*loaders)
        if history[-1]["best"]:
            save_checkpoint(best,head,saved["epoch"],selection.best,snapshot)
    fit_started=time.perf_counter()
    for epoch in range(len(history)+1,config.epochs+1):
        if (output/"PAUSE").exists():
            print("PAUSED: last completed epoch retained",flush=True)
            return
        if selection.bad_epochs>=selection.patience:
            break
        begin=time.perf_counter()
        fit=run_epoch(head,loaders[0],loss,"cpu",optimizer=optimizer,name=f"A30 train {epoch}")
        validation=run_epoch(head,loaders[1],loss,"cpu",name=f"A30 val {epoch}")
        improved,_=selection.update(validation["macro_f1"])
        history.append({"epoch":epoch,"train":fit,"validation":validation,"best":improved,
                        "seconds":time.perf_counter()-begin})
        save_checkpoint(last,head,epoch,selection.best,snapshot,
                        training_state=capture_training_state(optimizer,selection,history,*loaders))
        if improved:
            save_checkpoint(best,head,epoch,selection.best,snapshot)
        write_json(output/"history.json",history)
        print(f"epoch {epoch}: validation Macro-F1 {validation['macro_f1']:.6f}",flush=True)
    return best,selection,history,fit_started


def run(prepared,output,artifacts,permission=None):
    transfer=permission is not None
    stage="A30.4" if transfer else "A30"
    if (not output.resolve().is_relative_to((artifacts/stage).resolve())
            or output.resolve().is_relative_to(prepared.resolve())):
        raise ValueError(f"Keep output in artifacts/{stage}, outside prepared inputs")
    torch.set_num_threads(4)
    seed_everything(42)
    output.mkdir(parents=True,exist_ok=True)
    coverage=json.loads((prepared/"coverage.json").read_text(encoding="utf-8"))
    if coverage["pilot"] or coverage["split_sizes"]!={"train":6366,"val":2106}:
        raise ValueError("Complete A20 train/val preparation is required")
    started=time.perf_counter()
    cpu_start=time.process_time()
    with closing(sqlite3.connect((prepared/"faces.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as db:
        face_config=json.loads(db.execute("SELECT value FROM provenance WHERE id=1").fetchone()[0])
        if any(coverage[k]!=v for k,v in face_config.items()):
            raise ValueError("Detection provenance mismatch")
        face_rows=db.execute("SELECT sample_id,split,label,status,crop_sha FROM faces ORDER BY split,sample_id").fetchall()
        if (Counter(s for _,s,_,_,_ in face_rows)!=face_config["split_sizes"]
                or any(l not in EMOTION_CLASSES or status not in STATUSES or bool(h)!=(status=="accepted")
                       for _,_,l,status,h in face_rows)):
            raise ValueError("Face manifest completeness or label mismatch")
        if transfer:
            control=json.loads((artifacts/"A30/imagenet_control/result.json").read_text(encoding="utf-8"))
            identities=accepted_identities(face_rows)
            control_features=control["protocol"]["features"]
            if (Counter(s for s,_,_,_ in identities)!={"train":3676,"val":1017}
                    or digest(json.dumps(identities).encode())!=control_features["sample_order_sha256"]
                    or face_config!=control_features["face_provenance"]
                    or sha(artifacts/"A20/emotic_clean_manifest.jsonl")!=face_config["manifest_sha256"]):
                raise ValueError("Prepared faces do not match the paired ImageNet control")
            if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
                raise ValueError("Prepared faces database failed integrity check")
            print("A30.4 preflight: paired 3676 train / 1017 validation faces",flush=True)
            encoder=LibreFaceEncoder(artifacts/"A30/libreface.2.0.0.nupkg",permission)
        else:
            encoder=ImageNetEncoder(artifacts/"pretrained/checkpoints/resnet18-f37072fd.pth")
        cached=feature_cache(db,face_rows,encoder,output,face_config)
    if cached is None:
        return
    rows,provenance,feature_seconds=cached
    del encoder
    train,val=(Features(rows,split) for split in ("train","val"))
    counts={c:int((train.labels==i).sum()) for i,c in enumerate(EMOTION_CLASSES)}
    if not all(counts.values()):
        raise ValueError("A train class has no accepted face")
    write_json(output/"feature_summary.json",{"train":len(train),"val":len(val),
               "seconds":feature_seconds,"cpu_threads":4,"peak_working_set_bytes":peak_ram()})
    seed_everything(42)  # Encoder construction must not change the paired head initialization.
    config=TrainingConfig(batch_size=32)
    loaders=[make_split_loader(dataset,config,dataset.split) for dataset in (train,val)]
    head=torch.nn.Linear(512,7)
    loss=make_loss(config,counts)
    optimizer=make_optimizer(head,config)
    snapshot={"seed":42,"optimizer":"AdamW","lr":.001,"wd":.0001,"max_epochs":10,
              "patience":3,"min_delta":.0001,"selection":"val_macro_f1",
              "train_counts":counts,"class_weights":loss.weight.tolist(),"features":provenance,
              "feature_db_sha":sha(output/"features.sqlite")}
    if transfer:
        paired=control["protocol"]
        if any(snapshot[key]!=paired[key] for key in snapshot.keys()-{"features","feature_db_sha"}):
            raise ValueError("Training protocol differs from the ImageNet control")
        snapshot.update(batch_size=config.batch_size,num_workers=config.num_workers,
                        head="linear_512_to_7",class_weighting=config.class_weighting)
        write_json(output/"feature_cache_manifest.json",{"config":provenance,
                   "feature_db_sha256":snapshot["feature_db_sha"],"train":len(train),"val":len(val),
                   "samples":[{"split":s,"id":i,"label":l,"crop_sha256":h} for s,i,l,h in identities]})
    fit_result=fit_feature_head(output,snapshot,config,head,optimizer,loaders,loss)
    if fit_result is None:
        return
    best,selection,history,fit_started=fit_result
    chosen=load_checkpoint(best,head,"cpu")
    with torch.inference_mode():
        logits=head(val.values)
        guesses=logits.argmax(1)
    final=classification_metrics(val.labels,guesses)
    best_row=history[chosen["epoch"]-1]
    if final["confusion_matrix"]!=best_row["validation"]["confusion_matrix"]:
        raise ValueError("Best validation confusion not reproduced")
    extra={}
    if transfer:
        final["loss"]=best_row["validation"]["loss"]
        extra={"log_probs":logits.log_softmax(1),"weights":loss.weight}
    comparisons=a22_evaluation(face_rows,val,guesses,artifacts,face_config["manifest_sha256"],**extra)
    for name,metrics in {"control_face_subset":final,**{k:v for k,v in comparisons.items()
                                                      if isinstance(v,dict)}}.items():
        save_confusion(metrics,output/f"confusion_{name}",name)
    write_json(output/"history.json",history)
    timing={}
    if transfer:
        import statistics
        encoder=LibreFaceEncoder(artifacts/"A30/libreface.2.0.0.nupkg",permission)
        with closing(sqlite3.connect((prepared/"faces.sqlite").resolve().as_uri()+"?mode=ro",uri=True)) as db:
            crops=[]
            for identity in val.ids[:16]:
                blob=db.execute("SELECT crop FROM faces WHERE split='val' AND sample_id=?",(identity,)).fetchone()[0]
                with Image.open(BytesIO(blob)) as image:
                    crops.append(image.copy())
        with torch.inference_mode():
            head(torch.from_numpy(encoder.encode(crops[:1])))
            elapsed=[]
            for crop in crops:
                start=time.perf_counter()
                head(torch.from_numpy(encoder.encode([crop]))).softmax(1)
                elapsed.append((time.perf_counter()-start)*1000)
        timing={"inference_median_ms":statistics.median(elapsed),"inference_n":len(elapsed),
                "inference_scope":"aligned RGB to seven probabilities, CPU, one image",
                "early_stopped":selection.bad_epochs>=3 and len(history)<config.epochs,
                "bad_epochs":selection.bad_epochs,"best_checkpoint_sha256":sha(best),
                "train_val_macro_f1_gap":best_row["train"]["macro_f1"]-final["macro_f1"]}
    write_json(output/"result.json",{("libreface_face_subset" if transfer else "face_control"):final,
        **comparisons,**timing,"best_epoch":chosen["epoch"],
        "epochs":len(history),"train_macro_f1":best_row["train"]["macro_f1"],"fit_epoch_seconds":sum(r["seconds"] for r in history),
        "fit_current_session_seconds":time.perf_counter()-fit_started,
        "session_wall_seconds":time.perf_counter()-started,"session_cpu_seconds":time.process_time()-cpu_start,
        "peak_working_set_bytes":peak_ram(),"feature_seconds":feature_seconds,"protocol":snapshot,
        "test_evaluations":0,"libreface_training":transfer})
    print("LIBREFACE_TRANSFER_COMPLETE" if transfer else "FACE_CONTROL_COMPLETE",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("prepared","output","artifacts"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--permission",type=Path,help="Local record of the approved LibreFace research scope")
    run(**vars(parser.parse_args()))
