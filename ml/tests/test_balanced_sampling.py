from types import SimpleNamespace

import pytest
import torch

from ani_kureleri_ml.train_balanced import balanced_loader


class Fixture:
    split = 'train'
    records = [SimpleNamespace(label=label) for label in ['joy'] * 8 + ['anger'] * 2]
    class_counts = {'joy': 8, 'anger': 2}

    def __len__(self):
        return len(self.records)


def test_inverse_frequency_sampler_and_resume():
    loader = balanced_loader(Fixture())
    sampler = loader.sampler
    assert sampler.replacement and sampler.num_samples == 10
    assert sampler.weights.tolist() == [1/8] * 8 + [1/2] * 2
    assert sampler.generator is loader.generator
    state = loader.generator.get_state()
    draw = list(sampler)
    loader.generator.set_state(state)
    assert list(sampler) == draw
    assert torch.equal(sampler.weights[:8].sum(), sampler.weights[8:].sum())


def test_sampler_rejects_validation_and_test():
    for split in ('val', 'test'):
        with pytest.raises(ValueError):
            balanced_loader(SimpleNamespace(split=split))
