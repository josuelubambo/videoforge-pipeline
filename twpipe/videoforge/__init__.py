"""Offline reconstruction interfaces. No historical implementation is restored.

Every interface deliberately raises NotImplementedError until an independently
reviewed local implementation is supplied. No network or publication API exists.
"""
from abc import ABC, abstractmethod


class ScriptStage(ABC):
    @abstractmethod
    def build(self, article):
        """Return a script mapping from an article mapping."""
        raise NotImplementedError("Offline script implementation required")


class VoiceStage(ABC):
    @abstractmethod
    def synthesize(self, script, output_dir):
        """Use a locally installed TTS engine; return local audio metadata."""
        raise NotImplementedError("Local TTS implementation required")


class VisualsStage(ABC):
    @abstractmethod
    def build(self, plan, output_dir):
        """Use locally supplied assets; return visual metadata."""
        raise NotImplementedError("Local visuals implementation required")


class EditStage(ABC):
    @abstractmethod
    def assemble(self, plan, audio, visuals, output_dir):
        """Assemble local media into a local intermediate artifact."""
        raise NotImplementedError("Local editing implementation required")


class ExportStage(ABC):
    @abstractmethod
    def export(self, montage, output_dir):
        """Export a local video file; never publish it."""
        raise NotImplementedError("Local video export implementation required")


__all__ = [
    "ScriptStage", "VoiceStage", "VisualsStage", "EditStage", "ExportStage",
]
