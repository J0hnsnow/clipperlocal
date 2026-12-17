"""Pydantic request bodies."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class SelectVideoRequest(BaseModel):
    path: str = Field(min_length=1, max_length=2000)


class TranscribeRequest(BaseModel):
    language: str = Field(default="en", max_length=16)


class SuggestRequest(BaseModel):
    # Reserved for future options; suggestions are deterministic from the transcript.
    pass


class ClipUpdate(BaseModel):
    start: Optional[float] = None
    end: Optional[float] = None
    hook: Optional[str] = Field(default=None, max_length=400)
    title: Optional[str] = Field(default=None, max_length=200)
    summary: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[Literal["pending", "approved", "rejected"]] = None


class ExportRequest(BaseModel):
    on_conflict: Literal["ask", "overwrite", "unique"] = "ask"
    include_original_audio: bool = False


class YouTubeDownloadRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500)
