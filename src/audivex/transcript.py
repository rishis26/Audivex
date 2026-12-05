"""Safe transcript normalization for structured and unstructured inputs."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from audivex.models import ConversationTurn, SourceType, SpeakerRole, Transcript

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPEAKER_LINE_RE = re.compile(
    r"^\s*(?:\[\s*([^\]]+?)\s*\]|([A-Za-z][A-Za-z0-9 _-]{0,30}))\s*:\s*(.+?)\s*$"
)

_AGENT_ALIASES = frozenset({"agent", "assistant", "bot", "ai", "ai agent", "voice agent", "system"})
_USER_ALIASES = frozenset({"user", "caller", "customer", "human", "client"})


def sanitize_text(text: str) -> str:
    """Strip unsafe control characters while preserving standard whitespace."""
    return _CONTROL_CHAR_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n").strip()


def normalize_speaker(label: str | None) -> SpeakerRole:
    """Map free-form speaker labels to canonical SpeakerRole values."""
    if not label:
        return "unknown"
    cleaned = sanitize_text(label).lower()
    if cleaned in _AGENT_ALIASES:
        return "agent"
    if cleaned in _USER_ALIASES:
        return "user"
    return "unknown"


def _parse_raw_turns(raw_text: str) -> tuple[list[ConversationTurn], list[str]]:
    turns: list[ConversationTurn] = []
    warnings: list[str] = []
    unlabeled_lines = 0

    for line in raw_text.splitlines():
        cleaned_line = sanitize_text(line)
        if not cleaned_line:
            continue

        match = _SPEAKER_LINE_RE.match(cleaned_line)
        if match:
            raw_speaker = match.group(1) or match.group(2)
            utterance = match.group(3).strip()
            speaker = normalize_speaker(raw_speaker)
            if speaker == "unknown":
                warnings.append(f"unknown_speaker_label:{raw_speaker.strip()}")
        else:
            utterance = cleaned_line
            speaker = "unknown"
            unlabeled_lines += 1

        if utterance:
            turns.append(
                ConversationTurn(
                    turn_index=len(turns),
                    speaker=speaker,
                    text=utterance,
                )
            )

    if unlabeled_lines > 0:
        warnings.append(f"unlabeled_lines:{unlabeled_lines}")
    return turns, warnings


def _normalize_structured_turns(
    raw_turns: Sequence[ConversationTurn | dict[str, Any]],
) -> tuple[list[ConversationTurn], list[str]]:
    normalized: list[ConversationTurn] = []
    warnings: list[str] = []
    prev_start: float | None = None

    for expected_idx, item in enumerate(raw_turns):
        if isinstance(item, ConversationTurn):
            raw_dict = item.model_dump()
        elif isinstance(item, dict):
            raw_dict = dict(item)
        else:
            warnings.append(f"malformed_turn_skipped:{expected_idx}")
            continue

        text = sanitize_text(str(raw_dict.get("text", "")))
        if not text:
            warnings.append(f"empty_turn_skipped:{expected_idx}")
            continue

        raw_speaker = raw_dict.get("speaker")
        speaker: SpeakerRole = (
            raw_speaker
            if raw_speaker in ("agent", "user", "unknown")
            else normalize_speaker(str(raw_speaker) if raw_speaker is not None else None)
        )

        orig_idx = raw_dict.get("turn_index")
        if orig_idx is not None and orig_idx != len(normalized):
            warnings.append("reindexed_non_sequential_turns")

        start_sec = _coerce_non_negative_float(raw_dict.get("start_sec"))
        end_sec = _coerce_non_negative_float(raw_dict.get("end_sec"))
        if start_sec is not None and end_sec is not None and end_sec < start_sec:
            warnings.append(f"invalid_turn_duration:{len(normalized)}")
            end_sec = None

        if start_sec is not None and prev_start is not None and start_sec < prev_start:
            warnings.append("non_monotonic_timestamps")
        if start_sec is not None:
            prev_start = start_sec

        normalized.append(
            ConversationTurn(
                turn_index=len(normalized),
                speaker=speaker,
                text=text,
                start_sec=start_sec,
                end_sec=end_sec,
            )
        )

    return normalized, _dedupe_preserve_order(warnings)


def _coerce_non_negative_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed < 0.0 or parsed != parsed:  # rejects negative and NaN
        return None
    return parsed


def _dedupe_preserve_order(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def build_transcript(
    conversation_id: str,
    *,
    raw_text: str | None = None,
    turns: Sequence[ConversationTurn | dict[str, Any]] | None = None,
    source_type: SourceType = "transcript",
    metadata: dict[str, Any] | None = None,
) -> Transcript:
    """Construct a validated, normalized Transcript from structured turns or raw text."""
    warnings: list[str] = []
    cleaned_raw = sanitize_text(raw_text) if raw_text is not None else ""

    normalized_turns: list[ConversationTurn] = []
    if turns is not None:
        normalized_turns, turn_warnings = _normalize_structured_turns(turns)
        warnings.extend(turn_warnings)

    if not normalized_turns and cleaned_raw:
        normalized_turns, parse_warnings = _parse_raw_turns(cleaned_raw)
        warnings.extend(parse_warnings)

    if not cleaned_raw and normalized_turns:
        cleaned_raw = "\n".join(
            f"{turn.speaker.upper()}: {turn.text}" for turn in normalized_turns
        )

    if not normalized_turns:
        warnings.append("empty_transcript")

    return Transcript(
        conversation_id=conversation_id,
        source_type=source_type,
        turns=normalized_turns,
        raw_text=cleaned_raw,
        warnings=_dedupe_preserve_order(warnings),
        metadata=dict(metadata) if metadata else {},
    )
