"""Forced alignment helpers."""

from __future__ import annotations

import contextlib
from itertools import repeat
import warnings
from pathlib import Path
from typing import Any, Literal

from .audio import write_wav_segment
from .errors import AlignmentError
from .models import AlignedChunk, AlignedToken, TranscriptChunk


class AlignmentTooLongError(AlignmentError):
    """The transcript is too dense or long for the CTC emission length."""


def is_japanese_language(language: str) -> bool:
    return language.lower() in {"ja", "jp", "jpn"}


def ctc_language_code(language: str) -> str:
    normalized = language.lower()
    if normalized in {"ja", "jp", "jpn"}:
        return "jpn"
    return language


def _precise_emission_stride_ms(audio_waveform, emissions) -> float:
    if emissions.size(0) <= 0:
        raise AlignmentError("Alignment emissions were empty")
    return float(audio_waveform.size(0)) * 1000.0 / float(emissions.size(0)) / 16000.0


def proportional_alignment(item: TranscriptChunk, language: str) -> AlignedChunk:
    text = item.text
    chars = list(text) if is_japanese_language(language) else text.split()
    chars = [c for c in chars if c.strip()]
    if not chars:
        return AlignedChunk(chunk=item.chunk, text=text, tokens=[], fallback=True)
    duration = max(item.chunk.end - item.chunk.start, 0.001)
    step = duration / len(chars)
    kind: Literal["char", "word"] = "char" if is_japanese_language(language) else "word"
    tokens = [
        AlignedToken(
            text=part,
            start=item.chunk.start + i * step,
            end=item.chunk.start + (i + 1) * step,
            kind=kind,
        )
        for i, part in enumerate(chars)
    ]
    return AlignedChunk(chunk=item.chunk, text=text, tokens=tokens, fallback=True)


class ForcedAligner:
    def __init__(
        self,
        model_name: str,
        language: str,
        device: str,
        split_size: str,
        temp_dir: Path,
        sample_rate: int,
        emission_batch_size: int = 4,
        torch_threads: int | None = None,
        retain_ctc_support: bool = False,
    ) -> None:
        self.model_name = model_name
        self.language = language
        self.ctc_language = ctc_language_code(language)
        self.requested_device = device
        self.device = device
        self.split_size = split_size
        self.temp_dir = temp_dir
        self.sample_rate = sample_rate
        self.emission_batch_size = emission_batch_size
        self.torch_threads = torch_threads
        self.retain_ctc_support = retain_ctc_support
        self.alignment_model: Any = None
        self.alignment_tokenizer: Any = None
        self._load_model()

    def _resolve_device(self) -> str:
        if self.device != "auto":
            return self.device
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda"
        except Exception:
            pass
        try:
            from .directml_alignment import directml_available

            if directml_available():
                return "directml"
        except Exception:
            pass
        return "cpu"

    def _load_model(self) -> None:
        try:
            from ctc_forced_aligner import load_alignment_model
            import torch
            from transformers.utils import logging as transformers_logging

            self.device = self._resolve_device()
            if self.device == "directml":
                self.emission_batch_size = 1
            if self.device in {"cpu", "directml"} and self.torch_threads:
                torch.set_num_threads(max(1, self.torch_threads))
                with contextlib.suppress(RuntimeError):
                    torch.set_num_interop_threads(1)
            transformers_logging.disable_progress_bar()
            warnings.filterwarnings(
                "ignore",
                message="The given buffer is not writable.*",
                category=UserWarning,
            )
            if self.device == "directml":
                from .directml_alignment import load_directml_alignment_model

                try:
                    prepared = load_directml_alignment_model(self.model_name)
                    self.alignment_model = prepared.model
                    self.alignment_tokenizer = prepared.tokenizer
                    print(
                        "Alignment backend: DirectML GPU "
                        f"({prepared.precision}, batch=1, accuracy-preserving metacommands disabled).",
                        flush=True,
                    )
                    return
                except Exception as exc:
                    if self.requested_device != "auto":
                        raise
                    print(
                        f"Warning: DirectML alignment initialization failed; using CPU. {exc}",
                        flush=True,
                    )
                    self.device = "cpu"
            self.alignment_model, self.alignment_tokenizer = load_alignment_model(
                self.device,
                model_path=self.model_name,
            )
        except ModuleNotFoundError as exc:
            if exc.name == "ctc_forced_aligner":
                raise AlignmentError(
                    "ctc_forced_aligner is required for alignment. Install Python requirements "
                    "from Settings or run pip install -r requirements.txt."
                ) from exc
            raise
        except Exception as exc:
            raise AlignmentError(f"Alignment model could not be loaded: {exc}") from exc

    def align(self, item: TranscriptChunk) -> AlignedChunk:
        if not item.text.strip():
            return AlignedChunk(chunk=item.chunk, text=item.text, tokens=[], fallback=False)
        if self.alignment_model is None or self.alignment_tokenizer is None:
            raise AlignmentError("Alignment model was not initialized")

        wav_path = item.chunk.wav_path or self.temp_dir / f"align_{item.chunk.index:05d}.wav"
        if item.chunk.wav_path is None:
            write_wav_segment(item.chunk.samples, self.sample_rate, wav_path)

        try:
            # ctc-forced-aligner has had CLI/API differences across releases.
            # Prefer its Python API when available; fall back to proportional
            # timing only for non-structural aligner failures.
            from ctc_forced_aligner import (
                generate_emissions,
                get_alignments,
                get_spans,
                load_audio,
                postprocess_results,
                preprocess_text,
            )

            audio_waveform = load_audio(
                str(wav_path),
                self.alignment_model.dtype,
                self.alignment_model.device,
            )
            emissions, _rounded_stride = generate_emissions(
                self.alignment_model,
                audio_waveform,
                batch_size=self.emission_batch_size,
            )
            stride = _precise_emission_stride_ms(audio_waveform, emissions)
            tokens_starred, text_starred = preprocess_text(
                item.text,
                romanize=True,
                language=self.ctc_language,
                split_size=self.split_size,
                star_frequency="edges",
            )
            segments, scores, blank_token = get_alignments(
                emissions,
                tokens_starred,
                self.alignment_tokenizer,
            )
            spans = get_spans(tokens_starred, segments, blank_token)
            results = postprocess_results(text_starred, spans, stride, scores)
            tokens = []
            # postprocess_results removes the edge wildcards and distributes
            # CTC blanks. Preserve the actual matched frames before that padding.
            from .ctc_padding import match_metadata

            matches = (match_metadata(text_starred, tokens_starred, spans, blank_token, stride, item.chunk.start)
                       if self.retain_ctc_support else repeat({}, len(results)))
            for result, metadata in zip(results, matches, strict=True):
                token_text = str(result.get("text", "")).strip()
                if not token_text:
                    continue
                start = item.chunk.start + float(result.get("start", 0.0))
                end = item.chunk.start + float(result.get("end", 0.0))
                tokens.append(
                    AlignedToken(
                        text=token_text,
                        start=max(item.chunk.start, min(start, item.chunk.end)),
                        end=max(item.chunk.start, min(end, item.chunk.end)),
                        kind="char" if self.split_size == "char" else "word",
                        metadata=dict(metadata),
                    )
                )
            if tokens:
                return AlignedChunk(chunk=item.chunk, text=item.text, tokens=tokens, fallback=False)
            if self.device == "directml":
                raise AlignmentError(f"DirectML alignment produced no tokens for chunk {item.chunk.index}")
        except ModuleNotFoundError as exc:
            if exc.name == "ctc_forced_aligner":
                raise AlignmentError(
                    "ctc_forced_aligner is required for alignment. Install Python requirements "
                    "from Settings or run pip install -r requirements.txt."
                ) from exc
            raise
        except Exception as exc:
            if _is_ctc_too_long_error(exc):
                raise AlignmentTooLongError(str(exc)) from exc
            if self.device == "directml":
                raise AlignmentError(
                    f"DirectML alignment failed for chunk {item.chunk.index}: {exc}"
                ) from exc
            print(f"Warning: alignment failed for chunk {item.chunk.index}; using proportional timing. {exc}")
        return proportional_alignment(item, self.language)


def _is_ctc_too_long_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return "targets length" in message and "too long" in message and "ctc" in message
