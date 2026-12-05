"""A31.3 deterministic EmoSet candidate selection and local human review."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from .emoset_prepare import SCENE_CLASSES, SPLITS, read_bytes, read_json, rgb_image
from .face_prepare import config_guard, sha
from .train import write_json

QUOTA = {"train": 256, "val": 64}
RESERVE = {"train": 288, "val": 72}
LIMIT = {"train": 768, "val": 192}
DEFAULT_OUTPUT = Path("ml/artifacts/A31.3")
SOURCE = Path("ml/artifacts/A31.2")
DETECTOR = Path("ml/artifacts/A30.3/nanodet.onnx")


def groups(manifest):
    grouped = defaultdict(list)
    with manifest.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            split, label = row["split"], row["scene_label"]
            if split not in SPLITS or label not in SCENE_CLASSES:
                raise ValueError("Unexpected split or scene class in A31.2 manifest")
            grouped[split, label].append(row)
    for values in grouped.values():
        values.sort(key=lambda row: hashlib.sha256(f"42:{row['sample_id']}".encode()).digest())
    return grouped


def human_hint(annotation):
    return bool(annotation.get("facial_expression") or annotation.get("human_action")
                or any(str(x).strip().casefold() in {"person", "human", "man", "woman", "boy", "girl"}
                       for x in (annotation.get("object") or ())))


def review_manifest(output, db, state):
    rows = [json.loads(raw) for raw, in db.execute(
        "SELECT data FROM candidate WHERE displayed=1 ORDER BY split,label,priority,rank")]
    counts = Counter((row["split"], row["scene_label"]) for row in rows)
    target = output/"candidates.json"
    write_json(target, {"source":state, "classes":SCENE_CLASSES, "quota":QUOTA, "candidates":rows,
                        "counts":{s:{l: counts[s,l] for l in SCENE_CLASSES} for s in SPLITS}})


def prepare(archive_path, output, limits=None, expand=False):
    from .photo_analysis import MAX_PEOPLE, NanoDetPeople, validated_boxes

    limits = limits or LIMIT
    output.mkdir(parents=True, exist_ok=True)
    (output/"thumbs").mkdir(exist_ok=True)
    if (output/"decisions.json").exists():
        raise ValueError("Use supplement to preserve recorded reviews")
    manifest = SOURCE/"clean_manifest.jsonl"
    audit = json.loads((SOURCE/"integrity.json").read_text(encoding="utf-8"))
    state = {"archive_sha256":sha(archive_path),"manifest_sha256":sha(manifest),
             "model_sha256":sha(DETECTOR),"seed":42,"version":1}
    if state["archive_sha256"] != audit["archive"]["sha256"]:
        raise ValueError("Archive differs from the A31.2 audit")
    model = NanoDetPeople(DETECTOR)
    source = groups(manifest)
    with ZipFile(archive_path) as archive, closing(sqlite3.connect(output/"candidates.sqlite")) as db:
        config_guard(db,state)
        db.execute("""CREATE TABLE IF NOT EXISTS candidate(
            split TEXT,label TEXT,rank INTEGER,priority INTEGER,data TEXT,displayed INTEGER DEFAULT 0,
            PRIMARY KEY(split,label,rank))""")
        db.commit()
        for split in SPLITS:
            for label in SCENE_CLASSES:
                complete = dict(db.execute(
                    "SELECT rank,priority FROM candidate WHERE split=? AND label=?", (split,label)))
                preferred = sum(value==0 for value in complete.values())
                no_boxes = sum(value<2 for value in complete.values())
                pending = []
                pool = source[split,label] if expand else source[split,label][:limits[split]]
                for prefer_clear in ((True,False) if expand else (True,)):
                    for rank,row in enumerate(pool,1):
                        selected_count = preferred if prefer_clear else no_boxes
                        if selected_count >= RESERVE[split] or (output/"PAUSE").exists():
                            break
                        if rank in complete:
                            continue
                        hint = human_hint(read_json(archive,row["annotation_member"]))
                        if expand and prefer_clear and hint:
                            continue
                        raw = read_bytes(archive,row["image_member"])
                        if hashlib.sha256(raw).hexdigest()!=row["image_sha256"]:
                            raise ValueError(f"Image differs from audited manifest: {row['sample_id']}")
                        im = rgb_image(raw)
                        detections = model.detect(im)
                        try:
                            detected = len(validated_boxes(detections,*im.size))
                        except ValueError as exc:
                            if str(exc)!=f"At most {MAX_PEOPLE} detected people can be analyzed per request.":
                                raise
                            detected = MAX_PEOPLE + 1
                        priority = 2 if detected else int(hint)
                        preferred += priority==0
                        no_boxes += priority<2
                        complete[rank] = priority
                        review_id = f"{split}-{label}-{rank:04d}"
                        result = {**row,"review_id":review_id,"person_boxes":detected,"metadata_hint":hint,
                                  "priority":priority,"rank":rank}
                        pending.append((split,label,rank,priority,json.dumps(result)))
                        if len(pending)>=16:
                            save_candidates(db,pending)
                            pending.clear()
                if pending:
                    save_candidates(db,pending)
                size = 160 if expand and split=="val" and no_boxes<QUOTA[split] else RESERVE[split]
                chosen = publish_group(archive,db,output,split,label,size)
                review_manifest(output,db,state)
                print(f"{split}/{label}: {len(chosen)} review candidates, {preferred} with no box or hint",flush=True)
                if (output/"PAUSE").exists():
                    return


def save_candidates(db, pending):
    with db:
        db.executemany("INSERT INTO candidate (split,label,rank,priority,data) VALUES (?,?,?,?,?)",pending)


def publish_group(archive, db, output, split, label, size):
    chosen = db.execute("SELECT rank,data FROM candidate WHERE split=? AND label=? "
                        "ORDER BY priority, CASE WHEN priority=2 THEN json_extract(data,'$.person_boxes') ELSE 0 END, "
                        "CASE WHEN priority=2 THEN json_extract(data,'$.metadata_hint') ELSE 0 END, rank LIMIT ?",
                        (split,label,size)).fetchall()
    for _,raw in chosen:
        item = json.loads(raw)
        path = output/"thumbs"/f"{item['review_id']}.jpg"
        if not path.exists():
            thumb = rgb_image(read_bytes(archive,item["image_member"]))
            thumb.thumbnail((320,230))
            thumb.save(path,quality=86)
    with db:
        db.execute("UPDATE candidate SET displayed=0 WHERE split=? AND label=?", (split,label))
        db.executemany("UPDATE candidate SET displayed=1 WHERE split=? AND label=? AND rank=?",
                       ((split,label,rank) for rank,_ in chosen))
    return chosen


def supplement(archive_path, output):
    """Append reserves for deficient groups while keeping prior review IDs and order."""
    target = output/"candidates.json"
    payload = json.loads(target.read_text(encoding="utf-8"))
    rows = payload["candidates"]
    decisions = json.loads((output/"decisions.json").read_text(encoding="utf-8"))
    by_group = Counter((r["split"],r["scene_label"],decisions.get(r["review_id"],"pending")) for r in rows)
    if set(decisions)-{r["review_id"] for r in rows} or set(decisions.values())-{"accept","reject","uncertain"}:
        raise ValueError("Unrecognized recorded decisions")
    if sha(archive_path)!=payload["source"]["archive_sha256"]:
        raise ValueError("Archive differs from the review source")
    shown = {r["review_id"] for r in rows}
    by_hash = {r["image_sha256"] for r in rows}
    added = {}
    with ZipFile(archive_path) as archive, closing(sqlite3.connect(output/"candidates.sqlite")) as db:
        config_guard(db,payload["source"])
        for split in SPLITS:
            for label in SCENE_CLASSES:
                deficit = QUOTA[split]-by_group[split,label,"accept"]
                if deficit<=0 or by_group[split,label,"pending"]:
                    continue
                candidates = db.execute(
                    "SELECT data FROM candidate WHERE split=? AND label=? "
                    "ORDER BY priority,json_extract(data,'$.person_boxes'),json_extract(data,'$.metadata_hint'),rank",
                    (split,label))
                for raw, in candidates:
                    row = json.loads(raw)
                    if row["review_id"] in shown or row["image_sha256"] in by_hash:
                        continue
                    blob = read_bytes(archive,row["image_member"])
                    if hashlib.sha256(blob).hexdigest()!=row["image_sha256"]:
                        raise ValueError("Candidate image digest differs")
                    thumbnail = rgb_image(blob)
                    thumbnail.thumbnail((320,230))
                    thumbnail.save(output/"thumbs"/f"{row['review_id']}.jpg", quality=86)
                    rows.append(row)
                    shown.add(row["review_id"])
                    by_hash.add(row["image_sha256"])
                    payload["counts"][split][label] += 1
                    key = f"{split}/{label}"
                    added[key] = added.get(key,0)+1
                    if added[key]>=min(200,max(96,deficit*6)):
                        break
    if added:
        write_json(target,payload)
    print(json.dumps(added),flush=True)


@dataclass
class Review:
    output: Path
    payload: dict
    archive: ZipFile

    def __post_init__(self):
        self.candidates = {row["review_id"]:row for row in self.payload["candidates"]}
        self.token = secrets.token_urlsafe(24)
        self.decisions = self.output/"decisions.json"

    def manifest(self):
        approved = json.loads(self.decisions.read_text(encoding="utf-8")) if self.decisions.exists() else {}
        selected = []
        counts = {s:{l:0 for l in SCENE_CLASSES} for s in SPLITS}
        for row in self.candidates.values():
            key = row["review_id"]
            split,label = row["split"],row["scene_label"]
            if approved.get(key)=="accept" and counts[split][label]<QUOTA[split]:
                counts[split][label]+=1
                selected.append({**row,"human_review":"accepted"})
        ready = all(n==QUOTA[s] for s,classes in counts.items() for n in classes.values())
        write_json(self.output/"selection_status.json",{"ready_for_training":ready,"classes":counts})
        if ready:
            write_json(self.output/"scene_pilot_manifest.json",{"source":self.payload["source"],
                       "scene_classes":SCENE_CLASSES,"class_counts":counts,"samples":selected})
        else:
            (self.output/"scene_pilot_manifest.json").unlink(missing_ok=True)
        return approved,counts,ready

    def handler(self):
        review = self

        class Handler(BaseHTTPRequestHandler):
            def send(self, content, mimetype):
                self.send_response(200)
                self.send_header("Content-Type",mimetype)
                self.send_header("Content-Length",str(len(content)))
                self.send_header("Cache-Control","no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self):
                if self.headers.get("Host")!=f"127.0.0.1:{self.server.server_port}":
                    self.send_error(403)
                    return
                path = urlsplit(self.path).path
                if path=="/":
                    html = Path(__file__).with_name("scene_review.html").read_text(encoding="utf-8")
                    self.send(html.encode(),"text/html; charset=utf-8")
                elif path=="/state":
                    approved, counts, ready = review.manifest()
                    self.send(json.dumps({"items":review.payload["candidates"],"decisions":approved,
                        "counts":counts,"ready":ready,"token":review.token}).encode(),"application/json")
                else:
                    _, _, key = path.rpartition("/")
                    item = review.candidates.get(key)
                    if item is not None and path.startswith("/thumb/"):
                        self.send((review.output/"thumbs"/f"{key}.jpg").read_bytes(),"image/jpeg")
                    elif item is not None and path.startswith("/full/"):
                        raw = read_bytes(review.archive,item["image_member"])
                        if hashlib.sha256(raw).hexdigest()!=item["image_sha256"]:
                            self.send_error(409)
                            return
                        self.send(raw,"image/jpeg")
                    else:
                        self.send_error(404)

            def do_POST(self):
                origin = f"http://127.0.0.1:{self.server.server_port}"
                if (self.path!="/decision" or self.headers.get("Origin")!=origin
                        or self.headers.get("X-Review-Token")!=review.token):
                    self.send_error(403)
                    return
                try:
                    length = int(self.headers.get("Content-Length","0"))
                except ValueError:
                    self.send_error(400)
                    return
                if not 0<length<=2048:
                    self.send_error(400)
                    return
                body = parse_qs(self.rfile.read(length).decode())
                key, decision = body.get("id",[""])[0],body.get("decision",[""])[0]
                if key not in review.candidates or decision not in {"accept","reject","uncertain","clear"}:
                    self.send_error(400)
                    return
                approved = json.loads(review.decisions.read_text()) if review.decisions.exists() else {}
                if decision=="clear":
                    approved.pop(key,None)
                else:
                    approved[key]=decision
                write_json(review.decisions,approved)
                _,counts,ready = review.manifest()
                self.send(json.dumps({"counts":counts,"ready":ready}).encode(),"application/json")

        return Handler


def open_review(archive_path, output, port):
    payload = json.loads((output/"candidates.json").read_text(encoding="utf-8"))
    if archive_path.stat().st_size != 11288914945:
        raise ValueError("Incorrect EmoSet archive length")
    with ZipFile(archive_path) as archive, HTTPServer(("127.0.0.1",port),
                                                    Review(output,payload,archive).handler()) as server:
        print(f"http://127.0.0.1:{port}/",flush=True)
        server.serve_forever()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step",choices=("prepare","expand","supplement","review"))
    parser.add_argument("archive",type=Path)
    parser.add_argument("--output",type=Path,default=DEFAULT_OUTPUT)
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args()
    if args.step in ("prepare","expand"):
        prepare(args.archive,args.output,expand=args.step=="expand")
    elif args.step=="supplement":
        supplement(args.archive,args.output)
    else:
        open_review(args.archive,args.output,args.port)
