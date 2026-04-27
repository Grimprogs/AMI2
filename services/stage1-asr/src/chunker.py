# -*- coding: utf-8 -*-
import os
import math
from pydub import AudioSegment
from typing import List
from dataclasses import dataclass


@dataclass
class AudioChunk:
    index: int
    file_path: str
    start_ms: int
    end_ms: int
    duration_ms: int


def chunk_audio(
    audio_path: str,
    output_dir: str,
    chunk_duration_ms: int = 8 * 60 * 1000,   # 8 minutes
    overlap_ms: int = 30 * 1000                 # 30 second overlap
) -> List[AudioChunk]:
    """
    Split audio into overlapping chunks for Gemini processing.
    8 min chunks with 30s overlap ensures no utterance is cut off at boundaries.
    """
    os.makedirs(output_dir, exist_ok=True)

    audio = AudioSegment.from_file(audio_path)
    total_ms = len(audio)
    chunks = []
    index = 0
    start_ms = 0

    while start_ms < total_ms:
        end_ms = min(start_ms + chunk_duration_ms, total_ms)

        chunk_audio = audio[start_ms:end_ms]
        chunk_path = os.path.join(output_dir, f"chunk_{index:03d}.wav")
        chunk_audio.export(chunk_path, format="wav")

        chunks.append(AudioChunk(
            index=index,
            file_path=chunk_path,
            start_ms=start_ms,
            end_ms=end_ms,
            duration_ms=end_ms - start_ms
        ))

        # Move forward by chunk duration minus overlap
        start_ms += chunk_duration_ms - overlap_ms
        index += 1

    return chunks
