"""Read-only EmoSet train/val audit and resumable local person-detection pilot."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import sqlite3
import time
from zipfile import BadZipFile, ZipFile
import zlib

from PIL import Image, ImageDraw, ImageOps

from .face_prepare import config_guard, peak_ram, sha
from .scene_emotions import APP_MAPPING, SCENE_CLASSES
from .train import write_json

SPLITS = ("train", "val")
EXPECTED_COUNTS = {"train": 94481, "val": 5905}
MAX_MEMBER_BYTES = 64 * 1024**2
MAX_PIXELS = 30_000_000
PILOT_SEED = 42
PILOT_PER_CLASS = 16
QC_PER_GROUP = 2
HASH_DISTANCE = 3


@dataclass(frozen=True)
class Record:
    split: str
    index: int
    label: str
    identity: str
    image_path: str
    annotation_path: str


def package_prefix(archive):
    names = archive.namelist()
    if len(set(names)) != len(names):
        raise ValueError("Duplicate archive member names")
    members = set(names)
    roots = [name[:-len("info.json")] for name in names if PurePosixPath(name).name == "info.json"
             and all(name[:-len("info.json")] + f"{split}.json" in members for split in SPLITS)]
    if len(roots) != 1 or roots[0] + "test.json" not in members:
        raise ValueError("EmoSet archive layout does not match the documented split files")
    return roots[0]


def read_bytes(archive, name):
    member = archive.getinfo(name)
    if member.file_size > MAX_MEMBER_BYTES:
        raise ValueError("ZIP member exceeds local size cap")
    return archive.read(member)


def read_json(archive, name):
    return json.loads(read_bytes(archive, name))


def read_split(archive, base, split):
    if split not in SPLITS:
        raise ValueError("Only EmoSet train and validation are accessible")
    rows = read_json(archive, base + split + ".json")
    for index, row in enumerate(rows):
        if not isinstance(row, list) or len(row) not in (3, 4) or not all(isinstance(x, str) for x in row):
            raise ValueError(f"Invalid {split} record at row {index}")
        if len(row) == 3:
            label, image_path, annotation_path = row
            identity = PurePosixPath(image_path).stem
        else:
            label, identity, image_path, annotation_path = row
        if (label not in SCENE_CLASSES or not identity or PurePosixPath(identity).name != identity
                or "\\" in identity or identity in (".", "..")
                or image_path != f"image/{label}/{identity}.jpg"
                or annotation_path != f"annotation/{label}/{identity}.json"):
            raise ValueError(f"Unexpected {split} record paths at row {index}")
        yield Record(split, index, label, identity, image_path, annotation_path)


def rgb_image(blob):
    with Image.open(BytesIO(blob)) as source:
        if source.format != "JPEG" or source.width * source.height > MAX_PIXELS:
            raise ValueError("Unexpected format or pixel count")
        source.load()
        return ImageOps.exif_transpose(source).convert("RGB")


def difference_hash(image):
    gray = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = gray.tobytes()
    value = 0
    for start in range(0, len(pixels), 9):
        for idx in range(start, start + 8):
            value = (value << 1) | (pixels[idx] < pixels[idx + 1])
    return f"{value:016x}"


def scan_record(archive, base, record):
    issues = []
    raw_hash = pixels_hash = visual_hash = None
    width = height = None
    try:
        annotation = read_json(archive, base + record.annotation_path)
        if not isinstance(annotation, dict) or annotation.get("emotion", record.label) != record.label:
            issues.append("annotation_label_mismatch")
    except KeyError:
        issues.append("missing_annotation")
    except (ValueError, BadZipFile, OSError, zlib.error):
        issues.append("unreadable_annotation")
    try:
        blob = read_bytes(archive, base + record.image_path)
        rgb = rgb_image(blob)
        width, height = rgb.size
        raw_hash = hashlib.sha256(blob).hexdigest()
        pixels_hash = hashlib.sha256(f"{width}x{height}:".encode() + rgb.tobytes()).hexdigest()
        visual_hash = difference_hash(rgb)
    except KeyError:
        issues.append("missing_image")
    except (BadZipFile, OSError, zlib.error, Image.DecompressionBombError, SyntaxError, ValueError):
        issues.append("unreadable_image")
    return (record.split, record.index, record.label, record.identity, record.image_path,
            record.annotation_path, width, height, raw_hash, pixels_hash, visual_hash, ",".join(issues))


def scan(archive, base, records, db, output):
    db.execute("""CREATE TABLE IF NOT EXISTS scanned(
        split TEXT, row_id INTEGER, label TEXT, identity TEXT, image_path TEXT, annotation_path TEXT,
        width INTEGER, height INTEGER, image_sha TEXT, pixel_sha TEXT, visual_hash TEXT, issues TEXT,
        PRIMARY KEY(split, row_id))""")
    db.execute("CREATE TABLE IF NOT EXISTS timings (stage TEXT PRIMARY KEY, seconds REAL)")
    done = {(split, row) for split, row in db.execute("SELECT split,row_id FROM scanned")}
    pending = []
    batch_start = time.perf_counter()
    for record in records:
        if (output / "PAUSE").exists():
            return False
        if (record.split, record.index) in done:
            continue
        pending.append(scan_record(archive, base, record))
        if len(pending) == 128:
            save_scan_batch(db, pending, time.perf_counter() - batch_start)
            done.update((row[0], row[1]) for row in pending)
            if len(done) % 2048 == 0:
                print(f"EmoSet scan {len(done)}/{len(records)}", flush=True)
            pending.clear()
            batch_start = time.perf_counter()
    if pending:
        save_scan_batch(db, pending, time.perf_counter() - batch_start)
    return True


def save_scan_batch(db, rows, seconds):
    with db:
        db.executemany("INSERT INTO scanned VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        db.execute("INSERT INTO timings VALUES('scan',?) ON CONFLICT(stage) DO UPDATE "
                   "SET seconds=seconds+excluded.seconds", (seconds,))


def exact_groups(db, key):
    # Attribute names are from fixed in-module calls.
    return db.execute(
        f"SELECT {key}, count(*), count(DISTINCT split) FROM scanned WHERE {key} IS NOT NULL "
        f"GROUP BY {key} HAVING count(*)>1").fetchall()


def near_cross_split(rows):
    """Enumerate every <=3-bit cross-split candidate via four disjoint hash blocks."""
    index = defaultdict(list)
    for split, row_id, visual, width, height in rows:
        if split == "val":
            value = int(visual, 16)
            for shift in (0, 16, 32, 48):
                index[shift, (value >> shift) & 0xffff].append((row_id, value, width, height))
    for split, row_id, visual, width, height in rows:
        if split != "train":
            continue
        value = int(visual, 16)
        matches = set()
        for shift in (0, 16, 32, 48):
            matches.update(index.get((shift, (value >> shift) & 0xffff), ()))
        for val_id, other, vw, vh in sorted(matches):
            distance = (value ^ other).bit_count()
            if distance <= HASH_DISTANCE and abs(width*vh - vw*height) <= .05 * max(width*vh, vw*height):
                yield row_id, val_id, distance


def make_manifest(db, output):
    rejected = {}
    summary = {}
    for column in ("identity", "image_path", "image_sha", "pixel_sha"):
        db.execute(f"CREATE INDEX IF NOT EXISTS scanned_{column} ON scanned({column})")
        groups = exact_groups(db, column)
        summary[column] = {"groups": len(groups), "cross_split_groups": sum(n == 2 for _, _, n in groups)}
        for value, _, _ in groups:
            group = db.execute(
                f"SELECT split,row_id,label FROM scanned WHERE {column}=? AND issues='' "
                "ORDER BY (split='val') DESC,row_id", (value,)).fetchall()
            eligible = group if len({r[2] for r in group}) > 1 else group[1:]
            for split, row_id, _ in eligible:
                rejected.setdefault((split, row_id), f"duplicate_{column}")
    visual = db.execute("SELECT split,row_id,visual_hash,width,height FROM scanned "
                        "WHERE issues='' AND visual_hash IS NOT NULL ORDER BY split,row_id").fetchall()
    near_candidates = 0
    near_file = output / "near_cross_split.jsonl"
    near_temp = near_file.with_suffix(".tmp")
    with near_temp.open("w", encoding="utf-8") as stream:
        for train_id, val_id, distance in near_cross_split(visual):
            if ("train", train_id) in rejected or ("val", val_id) in rejected:
                continue
            near_candidates += 1
            stream.write(json.dumps({"train_row": train_id, "val_row": val_id, "hash_distance": distance}) + "\n")
            rejected.setdefault(("train", train_id), "near_val_candidate")
    near_temp.replace(near_file)
    target = output / "clean_manifest.jsonl"
    temporary = target.with_suffix(".tmp")
    counts = {split: Counter() for split in SPLITS}
    dropped = Counter()
    with temporary.open("w", encoding="utf-8") as stream:
        for row in db.execute("SELECT * FROM scanned ORDER BY split,row_id"):
            split, idx, label, identity, image, annotation, width, height, raw, rgb, visual_hash, issues = row
            if issues:
                continue
            issue = rejected.get((split, idx))
            if issue:
                dropped[split, issue] += 1
                continue
            counts[split][label] += 1
            stream.write(json.dumps({"split":split, "split_row":idx, "sample_id":identity, "scene_label":label,
                "app_emotion":APP_MAPPING.get(label), "image_member":image, "annotation_member":annotation,
                "image_sha256":raw, "pixel_sha256":rgb, "dhash":visual_hash, "width":width, "height":height}) + "\n")
    temporary.replace(target)
    return counts, summary, near_candidates, dropped


def pilot_selection(manifest):
    grouped = defaultdict(list)
    with manifest.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["split"] == "train":
                grouped[row["scene_label"]].append(row)
    for label in SCENE_CLASSES:
        # Rank the identities by a stable seeded hash, independent of runtime or row ordering.
        ranking = sorted(grouped[label], key=lambda row: hashlib.sha256(
            f"{PILOT_SEED}:{row['sample_id']}".encode()).digest())
        if len(ranking) < PILOT_PER_CLASS:
            raise ValueError(f"Not enough clean train rows for a balanced pilot: {label}")
        yield from ranking[:PILOT_PER_CLASS]


def run_pilot(archive, base, output, model, clean_counts, manifest=None):
    from .photo_analysis import NanoDetPeople, validated_boxes
    selection = list(pilot_selection(manifest or output / "clean_manifest.jsonl"))
    detector = NanoDetPeople(model)
    with closing(sqlite3.connect(output / "pilot.sqlite")) as db:
        config_guard(db, {"selection": [r["image_sha256"] for r in selection], "model": sha(model)})
        db.execute("""CREATE TABLE IF NOT EXISTS results(
            id TEXT PRIMARY KEY,label TEXT,boxes TEXT,seconds REAL)""")
        db.commit()
        done = {row[0] for row in db.execute("SELECT id FROM results")}
        for row in selection:
            if (output / "PAUSE").exists():
                return
            if row["sample_id"] in done:
                continue
            started = time.perf_counter()
            image = rgb_image(read_bytes(archive, base + row["image_member"]))
            detections = validated_boxes(detector.detect(image), *image.size)
            boxes = [{"bbox": b.xyxy, "score": b.score} for b in detections]
            with db:
                db.execute("INSERT INTO results VALUES (?,?,?,?)",
                           (row["sample_id"], row["scene_label"], json.dumps(boxes), time.perf_counter()-started))
        found = {i: (json.loads(b), s) for i, b, s in db.execute("SELECT id,boxes,seconds FROM results")}
    sheet = Image.new("RGB", (880, 8 * 146), "white")
    draw = ImageDraw.Draw(sheet)
    classes = {}
    for y, label in enumerate(SCENE_CLASSES):
        members = [row for row in selection if row["scene_label"] == label]
        groups = {True: [], False: []}
        for row in members:
            groups[bool(found[row["sample_id"]][0])].append(row)
        classes[label] = {"total":len(members), "person_detected":len(groups[True]),
                          "no_person_detected":len(groups[False]), "detection_rate":len(groups[True])/len(members)}
        draw.text((4,y*146+3), label, fill="black")
        for column, flag in enumerate((True, False)):
            for i, row in enumerate(groups[flag][:QC_PER_GROUP]):
                im = rgb_image(read_bytes(archive, base + row["image_member"]))
                size = im.size
                im.thumbnail((208,115))
                marks = ImageDraw.Draw(im)
                for item in found[row["sample_id"]][0]:
                    box = tuple(n * im.size[k%2] / size[k%2] for k,n in enumerate(item["bbox"]))
                    marks.rectangle(box,outline="red",width=2)
                x = (column*QC_PER_GROUP+i)*220
                sheet.paste(im,(x,y*146+19))
                draw.text((x+3,y*146+133), "person detected" if flag else "no person detected",fill="black")
    sheet.save(output/"pilot_qc.jpg", quality=89)
    wall = sum(seconds for _, seconds in found.values())
    report = {"seed":PILOT_SEED,"model_sha256":sha(model),"classes":classes,
               "seconds":wall,"peak_ram_bytes":peak_ram(),"samples":[{"id":i,"boxes":b,"seconds":s}
                 for i,(b,s) in found.items()],"estimated_clean_split_seconds":{
                   split:wall/len(selection)*sum(clean_counts[split].values()) for split in SPLITS}}
    write_json(output/"pilot.json", report)
    return report


def run(path, output, model, acquisition=None):
    clock = time.perf_counter()
    output.mkdir(parents=True, exist_ok=True)
    with ZipFile(path) as archive, closing(sqlite3.connect(output/"audit.sqlite")) as db:
        base = package_prefix(archive)
        info = read_json(archive, base+"info.json")
        if info.get("emotion", info).get("label2idx") != {label:i for i,label in enumerate(SCENE_CLASSES)}:
            raise ValueError("Unexpected EmoSet class mapping")
        records = [record for split in SPLITS for record in read_split(archive, base, split)]
        split_counts = Counter(row.split for row in records)
        if split_counts != EXPECTED_COUNTS:
            raise ValueError(f"Unexpected published train/val sizes: {dict(split_counts)}")
        stat = path.stat()
        provenance = {"version":1,"archive_size":stat.st_size,"sha256":sha(path),"archive_prefix":base,
                      "max_member_bytes":MAX_MEMBER_BYTES,"max_pixels":MAX_PIXELS}
        config_guard(db, provenance)
        db.commit()
        if not scan(archive, base, records, db, output):
            print("Paused; completed scan batches retained", flush=True)
            return
        clean, duplicates, near, dropped = make_manifest(db, output)
        issues = {split: Counter() for split in SPLITS}
        for split, flags in db.execute("SELECT split,issues FROM scanned WHERE issues!=''"):
            issues[split].update(flags.split(","))
        report = {"archive":provenance,"split_counts":split_counts,
                  "official_classes":{split:dict(Counter(r.label for r in records if r.split==split)) for split in SPLITS},
                  "clean_classes":clean,"issues":issues,"duplicate_groups":duplicates,"near_candidate_count":near,
                  "exclusions":{split:{why:n for (s,why),n in dropped.items() if s==split} for split in SPLITS},
                  "scan_seconds":db.execute("SELECT seconds FROM timings WHERE stage='scan'").fetchone()[0],
                  "current_audit_wall_seconds":time.perf_counter()-clock,"peak_ram_bytes":peak_ram(),
                  "test_split_opened":False}
        if acquisition is not None:
            report["acquisition"] = json.loads(acquisition.read_text(encoding="utf-8-sig"))
        write_json(output/"integrity.json", report)
        pilot = run_pilot(archive,base,output,model,clean)
        return (report, pilot) if pilot is not None else None


def write_completion_report(path, integrity, pilot):
    """Fill the completion section only after the full archive audit and pilot succeed."""
    start, end = "<!-- full-audit-start -->", "<!-- full-audit-end -->"
    original = path.read_text(encoding="utf-8")
    before, present, remainder = original.partition(start)
    _, finished, after = remainder.partition(end)
    if not present or not finished:
        raise ValueError("A31.2 report has no completion section")
    lines = [
        "## Tam arşiv sonuçları",
        "",
        f"Arşiv ve train/validation taraması tamamlandı. SHA-256: `{integrity['archive']['sha256']}`.",
        f"Denetim {integrity['scan_seconds']:.1f} sn sürdü. Süreç tepe RAM kullanımı "
        f"{integrity['peak_ram_bytes']/1024**2:.1f} MiB.",
    ]
    if acquisition := integrity.get("acquisition"):
        lines.append(f"Son indirme oturumu {acquisition['resume_wall_seconds']:.1f} sn sürdü. "
                     f"Tamamlandığında boş disk alanı {acquisition['free_after_bytes']/1024**3:.1f} GiB idi.")
    lines.extend(["", "| Sınıf | Temiz train | Temiz validation | Pilot kişi var | Pilot tespit yok |",
                  "| --- | ---: | ---: | ---: | ---: |"])
    for name in SCENE_CLASSES:
        train, val = (integrity["clean_classes"][split].get(name,0) for split in SPLITS)
        counts = pilot["classes"][name]
        lines.append(f"| {name} | {train} | {val} | {counts['person_detected']} | {counts['no_person_detected']} |")
    lines.extend(["", f"Tam arşivde {integrity['near_candidate_count']} train görüntüsü validation yakın kopya "
                  "adayı olarak bekletildi. Kopya grupları ve diğer dışlama gerekçeleri bütünlük JSON’unda.",
                  f"Train görüntü/etiket sorunları: `{dict(integrity['issues']['train'])}`. "
                  f"Validation görüntü/etiket sorunları: `{dict(integrity['issues']['val'])}`.",
                  f"Pilot işleme toplamı {pilot['seconds']:.2f} sn. Temiz train için tahmin "
                  f"{pilot['estimated_clean_split_seconds']['train']/60:.1f} dk, validation için "
                  f"{pilot['estimated_clean_split_seconds']['val']/60:.1f} dk.",
                  "", "[Bütünlük](../artifacts/A31.2/integrity.json) · [Temiz manifest]"
                  "(../artifacts/A31.2/clean_manifest.jsonl) · [Pilot](../artifacts/A31.2/pilot.json) · "
                  "[Yerel görsel kontrol](../artifacts/A31.2/pilot_qc.jpg)"])
    temporary = path.with_suffix(".tmp")
    temporary.write_text(before + start + "\n\n" + "\n".join(lines) + "\n\n" + end + after, encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=Path("ml/artifacts/A31.2"))
    parser.add_argument("--model", type=Path, default=Path("ml/artifacts/A30.3/nanodet.onnx"))
    parser.add_argument("--acquisition", type=Path)
    args = parser.parse_args()
    complete = run(args.archive, args.output, args.model, args.acquisition)
    report = Path("ml/reports/A31.2.md")
    if complete and args.output.resolve() == Path("ml/artifacts/A31.2").resolve() and report.is_file():
        write_completion_report(report, *complete)
