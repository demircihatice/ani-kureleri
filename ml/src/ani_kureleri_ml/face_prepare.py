"""A30.2 CPU face detection and conservative ownership matching."""
import argparse
from collections import Counter, defaultdict
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import random
import sqlite3
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from .clean_dataset import load_clean_manifest, load_person_context
from .emotions import EMOTION_CLASSES
from .train import write_json

YUNET_SHA = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
SETTINGS = {"confidence": .8, "nms": .3, "person_min_side": 320,
    "person_max_side": 640, "upscale_limit": 4, "face_min_native": 12,
    "alignment": "five-point similarity v1", "min_source_coverage": .70,
    "landmark_rmse_max": 20, "template": [[74,95],[150,95],[112,138],[83,171],[141,171]]}
STATUSES = ("accepted", "no_face", "ambiguous_owner", "alignment_failed")


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inside(points, box):
    x1, y1, x2, y2 = box
    return bool(((points[:, 0] >= x1) & (points[:, 0] < x2)
                 & (points[:, 1] >= y1) & (points[:, 1] < y2)).all())


def select_face(faces, target, competitors):
    """Prefer abstention whenever a candidate could belong to another person."""
    if not len(faces):
        return "no_face", None
    plausible = []
    for face in faces:
        if not np.isfinite(face).all() or min(face[2:4]) < SETTINGS["face_min_native"]:
            continue
        center = np.asarray([face[:2] + face[2:4] / 2])
        landmarks = face[4:14].reshape(5, 2)
        if inside(center, target):
            plausible.append((face, inside(landmarks, target)
                              and not any(inside(center, other) or inside(landmarks, other)
                                          for other in competitors)))
    if not plausible:
        return "no_face", None
    if len(plausible) != 1 or not plausible[0][1]:
        return "ambiguous_owner", None
    return "accepted", plausible[0][0]


def align(person, landmarks, cv):
    target = np.asarray(SETTINGS["template"], dtype=np.float64)
    # Least-squares orientation-preserving similarity, no random RANSAC.
    x, y = landmarks.T
    design = np.array([np.column_stack((x,-y,np.ones(5),np.zeros(5))),
                       np.column_stack((y,x,np.zeros(5),np.ones(5)))]).reshape(10,4)
    a,b,tx,ty = np.linalg.lstsq(design,target.T.flatten(),rcond=None)[0]
    transform = np.array([[a,-b,tx],[b,a,ty]])
    error = float(np.sqrt(np.mean(np.sum((landmarks @ transform[:,:2].T + transform[:,2] - target)**2,axis=1))))
    if error > SETTINGS["landmark_rmse_max"] or a <= 0 or abs(np.arctan2(b,a)) > np.pi/3:
        return None
    mask = cv.warpAffine(np.ones(person.shape[:2],np.uint8),transform,(224,224),flags=cv.INTER_NEAREST)
    if mask.mean() < SETTINGS["min_source_coverage"]:
        return None
    return Image.fromarray(cv.warpAffine(person,transform,(224,224),flags=cv.INTER_LINEAR,
                                         borderMode=cv.BORDER_CONSTANT,borderValue=(124,116,104)))


def candidates(person, detector, cv):
    height,width = person.shape[:2]
    scale = min(SETTINGS["upscale_limit"],640/max(height,width),max(1,320/min(height,width)))
    w,h = max(1,round(width*scale)),max(1,round(height*scale))
    # Pad to 32 so the DNN decoders use matching feature-grid dimensions.
    bgr = cv.resize(person[...,::-1],(w,h),interpolation=cv.INTER_LINEAR)
    padded = cv.copyMakeBorder(bgr,0,(-h)%32,0,(-w)%32,cv.BORDER_CONSTANT)
    detector.setInputSize((padded.shape[1],padded.shape[0]))
    _, faces = detector.detect(padded)
    if faces is None:
        return np.empty((0,15))
    faces = faces.astype(np.float64)
    faces[:,0:14:2] *= width/w
    faces[:,1:14:2] *= height/h
    return faces


def image_bytes(image):
    stream = BytesIO()
    image.save(stream,format="PNG")
    return stream.getvalue()


def pilot_records(records):
    rng = random.Random(42)
    return [r for label in EMOTION_CLASSES for r in rng.sample(
        [r for r in records if r.split=="train" and r.label==label],4)]


def peak_ram():
    import ctypes
    class Counters(ctypes.Structure):
        _fields_=[("size",ctypes.c_uint32),("faults",ctypes.c_uint32),
                  ("peak",ctypes.c_size_t),("rest",ctypes.c_size_t*7)]
    data=Counters()
    data.size=ctypes.sizeof(data)
    proc=ctypes.windll.kernel32.GetCurrentProcess
    proc.restype=ctypes.c_void_p
    info=ctypes.windll.psapi.GetProcessMemoryInfo
    info.argtypes=(ctypes.c_void_p,ctypes.POINTER(Counters),ctypes.c_uint32)
    if not info(proc(),ctypes.byref(data),data.size):
        raise ctypes.WinError()
    return data.peak


def config_guard(db, config):
    db.execute("CREATE TABLE IF NOT EXISTS provenance (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT)")
    canonical=json.dumps(config,sort_keys=True)
    old=db.execute("SELECT value FROM provenance WHERE id=1").fetchone()
    if old and old[0]!=canonical:
        raise ValueError("Existing artifact provenance differs")
    db.execute("INSERT OR IGNORE INTO provenance VALUES(1,?)",(canonical,))


def quality_sheet(db, path, pilot):
    for split in (("train",) if pilot else ("train","val")):
        for status in STATUSES:
            rows=db.execute("SELECT sample_id,label,qc,crop FROM faces WHERE split=? AND status=? AND qc IS NOT NULL ORDER BY label,sample_id",(split,status)).fetchall()
            if not pilot:
                seen=set()
                rows=[row for row in rows if row[1] not in seen and not seen.add(row[1])]
            if not rows:
                continue
            canvas=Image.new("RGB",(900,math.ceil(len(rows)/3)*168),"white")
            draw=ImageDraw.Draw(canvas)
            for i,(identity,label,thumb,crop) in enumerate(rows):
                x,y=i%3*300,i//3*168
                canvas.paste(ImageOps.contain(Image.open(BytesIO(thumb)),(150,140)),(x,y))
                if crop:
                    canvas.paste(ImageOps.contain(Image.open(BytesIO(crop)),(140,140)),(x+154,y))
                draw.text((x+4,y+144),f"{identity} {label} {status}",fill="black")
            canvas.save(path/f"qc_{split}_{status}.png")


def prepare(root, manifest, output, model, pilot):
    if output.resolve().is_relative_to(root.resolve()):
        raise ValueError("Keep derivatives outside EMOTIC")
    sys.path.insert(0,str(model.parent/"runtime"))
    import cv2 as cv
    cv.setNumThreads(2)
    if sha(model)!=YUNET_SHA:
        raise ValueError("YuNet digest mismatch")
    records=load_clean_manifest(root,manifest,splits=("train",) if pilot else ("train","val"))
    work=pilot_records(records) if pilot else records
    neighbors=defaultdict(list)
    for row in records:
        neighbors[row.split,row.relative_path].append(row)
    output.mkdir(parents=True,exist_ok=True)
    detector=cv.FaceDetectorYN.create(str(model),"",(320,320),.8,.3,5000,
                                      cv.dnn.DNN_BACKEND_OPENCV,cv.dnn.DNN_TARGET_CPU)
    with sqlite3.connect(output/"faces.sqlite",timeout=1) as db:
        config={"manifest_sha256":sha(manifest),"detector_sha256":YUNET_SHA,"opencv":cv.__version__,
                "opencv_threads":2,"settings":SETTINGS,"pilot":pilot,"split_sizes":dict(Counter(r.split for r in work))}
        config_guard(db,config)
        db.execute("""CREATE TABLE IF NOT EXISTS faces(
            sample_id TEXT, split TEXT, label TEXT, status TEXT, detection TEXT,
            crop BLOB, crop_sha TEXT, qc BLOB, seconds REAL, PRIMARY KEY(split,sample_id))""")
        db.commit()
        existing=db.execute("SELECT split,sample_id FROM faces").fetchall()
        done=set(existing)
        qc_counts=Counter(db.execute("SELECT split,label,status FROM faces WHERE qc IS NOT NULL").fetchall())
        for index,row in enumerate(work,1):
            if (output/"PAUSE").exists():
                print("PAUSED: committed samples retained",flush=True)
                return
            if (row.split,row.sample_id) in done:
                continue
            begin=time.perf_counter()
            person,_,box=load_person_context(row)
            pixels=np.asarray(person)
            faces=candidates(pixels,detector,cv)
            offset=np.array([box[0],box[1]])
            global_faces=faces.copy()
            global_faces[:,:2] += offset
            global_faces[:,4:14] += np.tile(offset,5)
            other=[r.bbox for r in neighbors[row.split,row.relative_path] if r.sample_id!=row.sample_id]
            status,face=select_face(global_faces,box,other)
            aligned=align(pixels,face[4:14].reshape(5,2)-offset,cv) if face is not None else None
            if status=="accepted" and aligned is None:
                status="alignment_failed"
            blob=image_bytes(aligned) if aligned else None
            qc=None
            qc_key=(row.split,row.label,status)
            if pilot or qc_counts[qc_key]<1:
                annotated=person.copy()
                draw=ImageDraw.Draw(annotated)
                for found in faces:
                    x,y,w,h=found[:4]
                    draw.rectangle((x,y,x+w,y+h),outline="red",width=2)
                    for px,py in found[4:14].reshape(5,2):
                        draw.ellipse((px-2,py-2,px+2,py+2),fill="yellow")
                annotated.thumbnail((150,140))
                qc=image_bytes(annotated)
                qc_counts[qc_key]+=1
            db.execute("INSERT INTO faces VALUES(?,?,?,?,?,?,?,?,?)",
                       (row.sample_id,row.split,row.label,status,json.dumps(global_faces.tolist()),blob,
                        hashlib.sha256(blob).hexdigest() if blob else None,qc,time.perf_counter()-begin))
            db.commit()
            if index%250==0 or pilot:
                print(f"face {index}/{len(work)} {row.split} {row.label} {status}",flush=True)
        totals={}
        for split in config["split_sizes"]:
            totals[split]={}
            for label in EMOTION_CLASSES:
                counts=dict(db.execute("SELECT status,count(*) FROM faces WHERE split=? AND label=? GROUP BY status",
                                       (split,label)).fetchall())
                total=sum(counts.values())
                totals[split][label]={"total":total,**{k:counts.get(k,0) for k in STATUSES},
                    "coverage":counts.get("accepted",0)/total if total else None}
        if sum(r["total"] for classes in totals.values() for r in classes.values())!=len(work):
            raise ValueError("Prepared sample count mismatch")
        quality_sheet(db,output,pilot)
        write_json(output/"coverage.json",config | {"classes":totals,
            "processing_seconds":db.execute("SELECT sum(seconds) FROM faces").fetchone()[0],
            "peak_working_set_bytes":peak_ram(),"rows":len(work)})
        print("FACE_PREP_COMPLETE",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("root","manifest","output","model"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",action="store_true")
    prepare(**vars(parser.parse_args()))
