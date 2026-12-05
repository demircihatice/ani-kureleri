"""Local stdio bridge for comparing the Android TypeScript pipeline with A31.5."""
import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
from PIL import ImageOps
import torch

from .edge_measure import cpu_session
from .edge_onnx import MODEL_FILES
from .emotion_decision import DecisionConfig
from .inference import MAX_BYTES, decode_crop
from .unified_photo import LocalModels, analyze_photo


def main():
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    root = Path("ml/artifacts")
    reference = LocalModels(root, root / "A30.4/permission_record.txt")
    sessions = {}
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if "photo" in request:
                with Path(request["photo"]).open("rb") as stream:
                    content = stream.read(MAX_BYTES + 1)
                image = ImageOps.exif_transpose(decode_crop(content))
                if request.get("a22_only", False):
                    aligner = SimpleNamespace(observe=reference.aligner.observe, align_face=lambda *_: None)
                    result = analyze_photo(
                        content, reference.detector, aligner, reference.person_model.predict_rgb_crop,
                        None, reference.scene_model.predict, DecisionConfig(),
                    )
                else:
                    result = reference.analyze(content, DecisionConfig())
                response = {"width": image.width, "height": image.height,
                            "rgb": base64.b64encode(image.tobytes()).decode("ascii"),
                            "reference": result}
            else:
                key = request["graph"]
                if key not in sessions:
                    sessions[key] = cpu_session(root / "A32.1" / MODEL_FILES[key])
                session = sessions[key]
                tensor = np.frombuffer(base64.b64decode(request["tensor"], validate=True), dtype="<f4")
                tensor = tensor.reshape(request["shape"])
                values = session.run(None, {session.get_inputs()[0].name: tensor})
                response = {meta.name: {"dims": list(array.shape),
                            "data": base64.b64encode(array.astype("<f4", copy=False).tobytes()).decode("ascii")}
                            for meta, array in zip(session.get_outputs(), values, strict=True)}
            print(json.dumps(response, allow_nan=False), flush=True)
        except (OSError, KeyError, RuntimeError, ValueError) as error:
            print(json.dumps({"error": str(error)}), flush=True)


if __name__ == "__main__":
    main()
