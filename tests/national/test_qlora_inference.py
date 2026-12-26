from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from societytwin.training import qlora_inference


def _install_fake_qlora_runtime(monkeypatch, *, adapter_loader):
    fake_torch = ModuleType("torch")
    fake_torch.cuda = SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None)
    fake_peft = ModuleType("peft")
    fake_peft.PeftModel = SimpleNamespace(from_pretrained=adapter_loader)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "peft", fake_peft)
    monkeypatch.setattr(
        qlora_inference,
        "_prepare_qlora_model_and_tokenizer",
        lambda _config: (object(), object(), None),
    )


def test_local_qlora_choice_scorer_returns_probabilities_for_allowed_options(monkeypatch, tmp_path) -> None:
    _install_fake_qlora_runtime(monkeypatch, adapter_loader=lambda *args, **kwargs: object())
    monkeypatch.setattr(
        qlora_inference,
        "score_causal_lm_choices",
        lambda *args, **kwargs: {"raw_logits": np.asarray([[0.0, 2.0, -1.0]])},
    )
    records = [SimpleNamespace(option_ids=["keep", "leave"])]

    scorer = qlora_inference.LocalQLoRAChoiceScorer(
        adapter_dir=tmp_path,
        base_model="test/base",
    )
    with scorer:
        probabilities = scorer.score(records)

    assert list(probabilities[0]) == ["keep", "leave"]
    assert probabilities[0]["leave"] > probabilities[0]["keep"]
    assert sum(probabilities[0].values()) == pytest.approx(1.0)
    assert scorer._model is None


def test_local_qlora_scorer_releases_base_model_when_adapter_loading_fails(monkeypatch, tmp_path) -> None:
    def fail_adapter_load(*args, **kwargs):
        raise RuntimeError("adapter load failed")

    _install_fake_qlora_runtime(monkeypatch, adapter_loader=fail_adapter_load)
    scorer = qlora_inference.LocalQLoRAChoiceScorer(
        adapter_dir=tmp_path,
        base_model="test/base",
    )

    with pytest.raises(RuntimeError, match="adapter load failed"):
        scorer.__enter__()

    assert scorer._base_model is None
    assert scorer._tokenizer is None
