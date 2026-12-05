from io import BytesIO
import pytest
import torch
from torch import nn
from PIL import Image
from ani_kureleri_ml import inference
from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.preprocessing import PersonContextTransform

def picture():
    out=BytesIO();Image.new('RGB',(48,95),'red').save(out,format='PNG');return out.getvalue()

@pytest.mark.parametrize('content',[b'',b'not image',b'\x89PNG\r\n\x1a\ncorrupt'])
def test_invalid(content):
    with pytest.raises(ValueError):inference.decode_crop(content)

def test_pinned_checkpoint_rejects_other_file(tmp_path):
    path=tmp_path/'model';path.write_bytes(b'other')
    with pytest.raises(ValueError,match='pinned'):inference.PersonInference(path)

def test_load_eval_transform_schema_and_no_grad(tmp_path,monkeypatch):
    from ani_kureleri_ml.input_model import create_input_model
    model=create_input_model(pretrained=False)
    payload={'class_names':list(EMOTION_CLASSES),'model_mode':'person','model_state_dict':model.state_dict()}
    path=tmp_path/'fixture.pt';torch.save(payload,path)
    import hashlib
    monkeypatch.setattr(inference,'A22_SHA256',hashlib.sha256(path.read_bytes()).hexdigest())
    service=inference.PersonInference(path)
    assert not service.model.training
    assert all(not p.requires_grad for p in service.model.parameters())
    seen=[]
    def hook(module,args):seen.append(torch.is_inference_mode_enabled())
    handle=service.model.register_forward_pre_hook(hook)
    output=service.predict(picture(),input_kind='person_crop')
    handle.remove()
    assert seen==[True]
    assert list(output['probabilities'])==list(EMOTION_CLASSES)
    assert sum(output['probabilities'].values())==pytest.approx(1,abs=1e-5)
    assert output['confidence']==max(output['probabilities'].values())
    assert output['model_version']=='A22'
    image=inference.decode_crop(picture())
    actual=service.transform(image,image)[0]
    expected=PersonContextTransform(training=False)(image,image)[0]
    assert actual.shape==(3,224,224) and torch.equal(actual,expected)
    with pytest.raises(ValueError):service.predict(picture(),input_kind='full_image')
