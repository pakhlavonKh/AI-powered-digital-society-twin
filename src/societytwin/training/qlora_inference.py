"""Reusable local QLoRA option-scoring runtime."""

from __future__ import annotations

import gc
from collections.abc import Sequence
from pathlib import Path
from typing import Self

from societytwin.training.corpus import GroundingCorpusRecord
from societytwin.training.qlora_trainer import (
    QLoRATrainingConfig,
    _prepare_qlora_model_and_tokenizer,
    score_causal_lm_choices,
)
from societytwin.uncertainty.calibration import softmax


class LocalQLoRAChoiceScorer:
    """Load one local adapter and score batches of finite-choice records."""

    def __init__(
        self,
        *,
        adapter_dir: Path | str,
        base_model: str,
        temperature: float = 1.0,
        max_seq_len: int = 768,
        enable_thinking: bool = False,
    ) -> None:
        if temperature <= 0:
            raise ValueError("QLoRA temperature must be positive.")
        self.adapter_dir = Path(adapter_dir)
        self.base_model_name = base_model
        self.temperature = temperature
        self.max_seq_len = max_seq_len
        self.enable_thinking = enable_thinking
        self._torch = None
        self._base_model = None
        self._model = None
        self._tokenizer = None

    def __enter__(self) -> Self:
        import torch
        from peft import PeftModel

        self._torch = torch
        try:
            config = QLoRATrainingConfig(
                base_model=self.base_model_name,
                load_in_4bit=bool(torch.cuda.is_available()),
                max_seq_len=self.max_seq_len,
                enable_thinking=self.enable_thinking,
            )
            self._base_model, self._tokenizer, _ = _prepare_qlora_model_and_tokenizer(config)
            self._model = PeftModel.from_pretrained(
                self._base_model,
                str(self.adapter_dir),
                local_files_only=True,
            )
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def score(self, records: Sequence[GroundingCorpusRecord]) -> list[dict[str, float]]:
        if self._model is None or self._tokenizer is None:
            raise RuntimeError("QLoRA scorer must be entered before scoring.")
        scored = score_causal_lm_choices(
            self._model,
            self._tokenizer,
            records,
            max_seq_len=self.max_seq_len,
            enable_thinking=self.enable_thinking,
        )
        raw_logits = scored["raw_logits"]
        return [
            {
                option_id: float(probability)
                for option_id, probability in zip(
                    record.option_ids,
                    softmax(raw_logits[index : index + 1, : len(record.option_ids)], temperature=self.temperature)[0],
                )
            }
            for index, record in enumerate(records)
        ]

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._model = None
        self._base_model = None
        self._tokenizer = None
        gc.collect()
        if self._torch is not None and self._torch.cuda.is_available():
            self._torch.cuda.empty_cache()
