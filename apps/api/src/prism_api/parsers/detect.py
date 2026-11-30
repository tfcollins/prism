"""Artifact kind detection — extension + magic bytes."""

from pathlib import PurePosixPath

from prism_api.models import ArtifactKind
from prism_api.parsers.vivado import sniff_vivado


def _has_prefix(data: bytes, prefix: bytes) -> bool:
    return data.startswith(prefix)


def _is_probably_text(data: bytes) -> bool:
    sample = data[:1024]
    return all(32 <= b < 127 or b in (9, 10, 13) for b in sample)


def detect_kind(filename: str, head: bytes) -> ArtifactKind:
    """Detect artifact kind by trusting magic bytes first, then extension, then content."""
    # Magic-byte fast paths
    if _has_prefix(head, b"\x93NUMPY"):
        return ArtifactKind.WAVEFORM_NPY
    if _has_prefix(head, b"\x89HDF\r\n\x1a\n"):
        return ArtifactKind.WAVEFORM_HDF5
    if _has_prefix(head, b"\x89PNG\r\n\x1a\n"):
        return ArtifactKind.IMAGE_PNG
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return ArtifactKind.WAV_AUDIO

    # Vivado / ADI HDL build outputs are recognised by content: ADI writes its
    # timing reports as `.log` and its utilization summary as `.csv`.
    vivado_kind = sniff_vivado(filename, head)
    if vivado_kind is not None:
        return vivado_kind

    # Extension-based
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".xml":
        # A libiio context dump opens with `<!DOCTYPE context …>` (always emitted)
        # and a root `<context …>`; JUnit never carries either. Everything else
        # with an .xml suffix is treated as JUnit. (Only archive files reach here
        # — the main JUnit upload is created with kind=JUNIT_XML directly.)
        lowered = head.lower()
        if b"<!doctype context" in lowered or b"<context " in lowered or b"<context>" in lowered:
            return ArtifactKind.IIO_CONTEXT_XML
        return ArtifactKind.JUNIT_XML
    if suffix in {".s1p", ".s2p"}:
        return ArtifactKind.SPECTRUM_TOUCHSTONE
    if suffix == ".csv":
        # Distinguish, by column shape: a wide matrix (>=3 numeric cols, many
        # rows) is a spectrogram; two columns a (frequency, power) spectrum;
        # otherwise a single-column waveform.
        from prism_api.parsers.spectrogram import is_spectrogram_csv
        from prism_api.parsers.spectrum import is_spectrum_csv

        if is_spectrogram_csv(head):
            return ArtifactKind.SPECTROGRAM
        return ArtifactKind.SPECTRUM_CSV if is_spectrum_csv(head) else ArtifactKind.WAVEFORM_CSV
    if suffix in {".npy"}:
        return ArtifactKind.WAVEFORM_NPY
    if suffix in {".h5", ".hdf5"}:
        return ArtifactKind.WAVEFORM_HDF5
    if suffix == ".wav":
        return ArtifactKind.WAV_AUDIO
    if suffix == ".png":
        return ArtifactKind.IMAGE_PNG
    if suffix in {".log", ".txt"}:
        return ArtifactKind.LOG_TEXT

    # Content-based fallbacks
    if _is_probably_text(head):
        return ArtifactKind.LOG_TEXT
    return ArtifactKind.OTHER_BINARY
