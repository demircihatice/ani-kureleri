"""Local-only comparison of explicitly selected person crops."""
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path

import torch

from .emotions import EMOTION_CLASSES
from .inference import MAX_BYTES, PersonInference


class A29Inference(PersonInference):
    def __init__(self, directory):
        result = json.loads((directory/'result.json').read_text(encoding='utf-8'))
        self._load(directory/'best_model.pt', device='cpu',
                   digest=result['checkpoint_sha256'], version='A29')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--person-crops', action='store_true',
                        help='Confirm each selected file is a crop of a person, not scenery.')
    parser.add_argument('--artifacts', type=Path, default=Path('ml/artifacts'))
    labels = parser.add_mutually_exclusive_group()
    labels.add_argument('--expected', choices=EMOTION_CLASSES)
    labels.add_argument('--expected-json', type=Path, help='Optional JSON object mapping filenames to labels.')
    parser.add_argument('--a22-only', action='store_true')
    args = parser.parse_args()
    if not args.person_crops:
        parser.error('Select checked person crops and explicitly pass --person-crops.')
    if not args.path.exists():
        parser.error('File or folder does not exist.')
    targets = sorted(p for p in args.path.iterdir() if p.is_file() and p.suffix.lower() in
                     {'.jpg','.jpeg','.png','.webp','.bmp'}) if args.path.is_dir() else [args.path]
    if not targets:
        parser.error('No images found.')
    if not args.a22_only and not (args.artifacts/'A29/result.json').is_file():
        parser.error('A29 has no completed result yet. Pass --a22-only to use A22.')
    expected = json.loads(args.expected_json.read_text(encoding='utf-8-sig')) if args.expected_json else {}
    if not isinstance(expected, dict) or any(v not in EMOTION_CLASSES for v in expected.values()):
        parser.error('Expected labels must be an object with only the seven model labels.')
    torch.set_num_threads(2)
    models = [PersonInference(args.artifacts/'A22/best_model.pt')]
    if not args.a22_only:
        models.append(A29Inference(args.artifacts/'A29'))
    rows = []
    failures = 0
    for path in targets:
        try:
            with path.open('rb') as stream:
                content = stream.read(MAX_BYTES + 1)
            for model in models:
                prediction = model.predict(content, input_kind='person_crop')
                row = {'file':path.name,'expected':expected.get(path.name,args.expected),
                       **{key:prediction[key] for key in ('model_version','emotion','confidence')},
                       **prediction['probabilities']}
                rows.append(row)
                print(json.dumps(row,ensure_ascii=True))
        except (OSError,ValueError) as exc:
            failures += 1
            print(f'{path.name}: {exc}')
    directory = args.artifacts/'A29'
    directory.mkdir(parents=True,exist_ok=True)
    path = directory/f"photo_comparison_{datetime.now():%Y%m%d_%H%M%S_%f}.csv"
    with path.open('x',encoding='utf-8-sig',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=['file','expected','model_version','emotion','confidence',*EMOTION_CLASSES])
        writer.writeheader()
        writer.writerows(rows)
    print(f'Local results: {path}')
    return int(failures > 0)


if __name__ == '__main__':
    raise SystemExit(main())
