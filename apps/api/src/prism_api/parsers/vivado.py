"""Vivado / ADI HDL build-output parsers.

Recognises and parses the files the ADI HDL ``make`` flow leaves in a project
directory (``hdl/projects/scripts/adi_project_xilinx.tcl``):

- ``<project>_vivado.log`` / ``vivado.log`` -- the Vivado session log;
- ``timing_synth.log`` / ``timing_impl.log`` -- ``report_timing_summary`` output
  (note the ``.log`` extension, so these are recognised by content);
- ``resource_utilization.csv`` -- written when ``ADI_GENERATE_UTILIZATION`` is set.

All functions are pure; ingest persists the results.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from prism_api.models import ArtifactKind
from prism_api.parsers.junit import ParsedCase, ParsedMeasurement, ParsedSuite

DEFAULT_FINDINGS_CAP = 200

# `report_timing_summary` header, e.g. "| Command      : report_timing_summary ..."
_TIMING_COMMAND = re.compile(rb"^\|\s*Command\s*:\s*report_timing_summary", re.MULTILINE)
_TIMING_TITLE = re.compile(rb"^Timing Summary Report\s*$", re.MULTILINE)
# Session banner: "****** Vivado v2025.1 (64-bit)" (stdout) or "# Vivado v2025.1 (64-bit)" (-log)
_BANNER = re.compile(r"^(?:\*+|#)\s*Vivado v(\d{4}\.\d+(?:\.\d+)?)", re.MULTILINE)
_HEADER_FIELD = re.compile(r"^\|\s*([A-Za-z][A-Za-z ]*?)\s*:\s*(.*?)\s*$")
_TOOL_VERSION = re.compile(r"Vivado v\.?(\d{4}\.\d+(?:\.\d+)?)")
_PROJECT_SOURCE = re.compile(r"^source\s+system_project\.tcl\s*$", re.MULTILINE)

_TIMING_COLUMNS = (
    "wns",
    "tns",
    "tns_failing_endpoints",
    "tns_total_endpoints",
    "whs",
    "ths",
    "ths_failing_endpoints",
    "ths_total_endpoints",
    "wpws",
    "tpws",
    "tpws_failing_endpoints",
    "tpws_total_endpoints",
)
_MET = "All user specified timing constraints are met."
_NOT_MET = "Timing constraints are not met."


@dataclass
class TimingSummary:
    device: str | None = None
    design: str | None = None
    design_state: str | None = None
    tool_version: str | None = None
    wns: float | None = None
    tns: float | None = None
    tns_failing_endpoints: int | None = None
    tns_total_endpoints: int | None = None
    whs: float | None = None
    ths: float | None = None
    ths_failing_endpoints: int | None = None
    ths_total_endpoints: int | None = None
    wpws: float | None = None
    tpws: float | None = None
    tpws_failing_endpoints: int | None = None
    tpws_total_endpoints: int | None = None
    constraints_met: bool | None = None

    @property
    def failed(self) -> bool:
        """Timing failed: Vivado says so, or any worst slack is negative."""
        if self.constraints_met is False:
            return True
        return any(v is not None and v < 0 for v in (self.wns, self.whs, self.wpws))


@dataclass
class VivadoBuildLog:
    version: str | None = None
    is_project_build: bool = False
    errors: list[str] = field(default_factory=list)
    critical_warnings: list[str] = field(default_factory=list)
    error_count: int = 0
    critical_warning_count: int = 0
    synth_finished: bool = False
    impl_finished: bool = False
    bitstream_written: bool = False
    timing_not_met: bool = False


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").replace("\x00", "")


def _is_timing_report(data: bytes) -> bool:
    return bool(_TIMING_COMMAND.search(data) or _TIMING_TITLE.search(data))


def _is_utilization_csv(data: bytes) -> bool:
    first = data.split(b"\n", 1)[0].lower()
    cols = [c.strip() for c in first.split(b",")]
    return b"worst_setup_slack" in cols or (b"lut" in cols and len(cols) >= 3)


def sniff_vivado(filename: str, data: bytes) -> ArtifactKind | None:
    """Return the Vivado artifact kind for ``data``, or None if it is not one."""
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".csv":
        return ArtifactKind.VIVADO_UTILIZATION if _is_utilization_csv(data) else None
    if suffix not in {".log", ".rpt", ".txt", ""}:
        return None
    if _is_timing_report(data):
        return ArtifactKind.VIVADO_TIMING
    if _BANNER.search(_decode(data[:4096])):
        return ArtifactKind.VIVADO_LOG
    return None


def _num(raw: str) -> float | None:
    try:
        return float(raw)
    except ValueError:
        return None


def parse_timing_report(data: bytes) -> TimingSummary:
    text = _decode(data)
    lines = text.splitlines()
    out = TimingSummary()

    for line in lines[:40]:
        m = _HEADER_FIELD.match(line)
        if not m:
            continue
        key, value = m.group(1).lower(), m.group(2)
        if key == "device":
            out.device = value or None
        elif key == "design":
            out.design = value or None
        elif key == "design state":
            out.design_state = value or None
        elif key == "tool version":
            ver = _TOOL_VERSION.search(value)
            out.tool_version = ver.group(1) if ver else None

    # "| Design Timing Summary" -> column titles -> dashes -> one row of numbers
    start = next((i for i, ln in enumerate(lines) if "Design Timing Summary" in ln), None)
    if start is not None:
        for ln in lines[start + 1 : start + 15]:
            parts = ln.split()
            if len(parts) != len(_TIMING_COLUMNS):
                continue
            try:
                values = [float(p) for p in parts]
            except ValueError:
                continue
            for name, v in zip(_TIMING_COLUMNS, values, strict=True):
                setattr(out, name, int(v) if name.endswith("endpoints") else v)
            break

    if _MET in text:
        out.constraints_met = True
    elif _NOT_MET in text:
        out.constraints_met = False
    return out


def parse_vivado_log(data: bytes, *, findings_cap: int = DEFAULT_FINDINGS_CAP) -> VivadoBuildLog:
    text = _decode(data)
    out = VivadoBuildLog()
    banner = _BANNER.search(text)
    out.version = banner.group(1) if banner else None
    out.is_project_build = bool(_PROJECT_SOURCE.search(text))

    for raw in text.splitlines():
        # Vivado echoes the TCL it sources as "#"/"##" lines -- never real messages.
        if raw.startswith("#"):
            continue
        line = raw.rstrip()
        if line.startswith("ERROR:"):
            out.error_count += 1
            if len(out.errors) < findings_cap:
                out.errors.append(line[:1000])
            if "Timing Constraints NOT met" in line:
                out.timing_not_met = True
        elif line.startswith("CRITICAL WARNING:"):
            out.critical_warning_count += 1
            if len(out.critical_warnings) < findings_cap:
                out.critical_warnings.append(line[:1000])
        elif line.endswith("] synth_1 finished"):
            out.synth_finished = True
        elif line.endswith("] impl_1 finished"):
            out.impl_finished = True
        elif line == "write_bitstream completed successfully":
            out.bitstream_written = True
    return out


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _utilization_columns(data: bytes) -> list[tuple[str, float, str | None]]:
    rows = [r for r in _decode(data).splitlines() if r.strip()]
    if len(rows) < 2:
        return []
    header = [h.strip() for h in rows[0].split(",")]
    values = [v.strip() for v in rows[1].split(",")]
    out: list[tuple[str, float, str | None]] = []
    for name, raw in zip(header, values, strict=False):
        key = _slug(name)
        value = _num(raw.rstrip("%").strip())
        if not key or value is None:
            continue
        unit = "%" if raw.endswith("%") else ("ns" if "slack" in key else None)
        out.append((key, value, unit))
    return out


def parse_utilization_csv(data: bytes) -> dict[str, float]:
    """Map each numeric column of a header+values CSV to ``{slug: value}``.

    Percent signs are dropped (values stay in percent); ``MMCM*`` becomes ``mmcm``.
    """
    return {key: value for key, value, _ in _utilization_columns(data)}


# --- synthesized `vivado_build` suite ---------------------------------------

SUITE_NAME = "vivado_build"
_CLASSNAME = "vivado"


@dataclass
class VivadoFile:
    name: str
    kind: ArtifactKind
    data: bytes


def _basename(name: str) -> str:
    return name.rsplit("/", 1)[-1].lower()


def archive_dir(name: str) -> str:
    """The directory part of an archive member name ("" at the archive root)."""
    return name.rsplit("/", 1)[0] if "/" in name else ""


def vivado_build_dirs(files: list[VivadoFile]) -> set[str]:
    """Archive directories that hold a Vivado *project* build's outputs.

    Timing reports and utilization CSVs only come from project builds; a session
    log counts only when it sourced ``system_project.tcl`` (IP-library logs don't).
    """
    dirs: set[str] = set()
    for f in files:
        if f.kind == ArtifactKind.VIVADO_LOG and not _PROJECT_SOURCE.search(_decode(f.data)):
            continue
        dirs.add(archive_dir(f.name))
    return dirs


def _pick_build_log(files: list[VivadoFile], cap: int) -> VivadoBuildLog | None:
    """The project build log; `<project>_vivado.log` wins over its `vivado.log` twin."""
    logs = [f for f in files if f.kind == ArtifactKind.VIVADO_LOG]
    logs.sort(key=lambda f: not _basename(f.name).endswith("_vivado.log"))
    for f in logs:
        parsed = parse_vivado_log(f.data, findings_cap=cap)
        if parsed.is_project_build:
            return parsed
    return None


def _pick_timing(files: list[VivadoFile]) -> tuple[TimingSummary | None, TimingSummary | None]:
    impl: TimingSummary | None = None
    synth: TimingSummary | None = None
    for f in files:
        if f.kind != ArtifactKind.VIVADO_TIMING:
            continue
        t = parse_timing_report(f.data)
        base = _basename(f.name)
        is_impl = base.startswith("timing_impl") or (
            not base.startswith("timing_synth") and t.design_state == "Routed"
        )
        is_synth = base.startswith("timing_synth") or (
            not is_impl and t.design_state == "Synthesized"
        )
        if is_impl and impl is None:
            impl = t
        elif is_synth and synth is None:
            synth = t
    return impl, synth


def _timing_measurements(prefix: str, t: TimingSummary) -> list[ParsedMeasurement]:
    out: list[ParsedMeasurement] = []
    for name in ("wns", "tns", "whs", "ths", "wpws", "tpws"):
        v = getattr(t, name)
        if v is not None:
            out.append(ParsedMeasurement(name=f"vivado.{prefix}.{name}", value=v, unit="ns"))
    for name in ("tns_failing_endpoints", "ths_failing_endpoints", "tpws_failing_endpoints"):
        v = getattr(t, name)
        if v is not None:
            out.append(ParsedMeasurement(name=f"vivado.{prefix}.{name}", value=float(v)))
    return out


def _fmt(v: float | None) -> str:
    return "n/a" if v is None else f"{v:g}"


def _timing_case(name: str, prefix: str, t: TimingSummary, *, gate: bool) -> ParsedCase:
    failed = gate and t.failed
    return ParsedCase(
        classname=_CLASSNAME,
        name=name,
        status="fail" if failed else "pass",
        duration_ms=0,
        failure_message=(
            f"Timing constraints not met: WNS {_fmt(t.wns)} ns, WHS {_fmt(t.whs)} ns, "
            f"WPWS {_fmt(t.wpws)} ns"
            if failed
            else None
        ),
        measurements=_timing_measurements(prefix, t),
    )


def build_vivado_suite(
    files: list[VivadoFile], *, findings_cap: int = DEFAULT_FINDINGS_CAP
) -> tuple[ParsedSuite, dict[str, str]] | None:
    """Turn ADI HDL build outputs into a `vivado_build` suite plus run tags.

    Only cases whose source file is present are created. Returns None when there
    is nothing build-related (e.g. only IP-library logs).
    """
    log = _pick_build_log(files, findings_cap)
    impl, synth = _pick_timing(files)
    util_file = next((f for f in files if f.kind == ArtifactKind.VIVADO_UTILIZATION), None)

    cases: list[ParsedCase] = []
    if log is not None:
        trace = "\n".join(log.errors + log.critical_warnings) or None
        cases.append(
            ParsedCase(
                classname=_CLASSNAME,
                name="build_log",
                status="fail" if log.error_count else "pass",
                duration_ms=0,
                failure_message=log.errors[0] if log.errors else None,
                failure_trace=trace if log.error_count else None,
                stdout=trace,
                measurements=[
                    ParsedMeasurement(name="vivado.errors", value=float(log.error_count)),
                    ParsedMeasurement(
                        name="vivado.critical_warnings", value=float(log.critical_warning_count)
                    ),
                ],
            )
        )
    if impl is not None:
        cases.append(_timing_case("timing_impl", "impl", impl, gate=True))
    if synth is not None:
        # ADI's flow does not gate on post-synthesis timing; record it only.
        cases.append(_timing_case("timing_synth", "synth", synth, gate=False))
    if log is not None:
        ok = log.bitstream_written and not log.timing_not_met
        reason = (
            "Timing Constraints NOT met (bitstream written as system_top_bad_timing)"
            if log.timing_not_met
            else "write_bitstream did not complete"
        )
        cases.append(
            ParsedCase(
                classname=_CLASSNAME,
                name="bitstream",
                status="pass" if ok else "fail",
                duration_ms=0,
                failure_message=None if ok else reason,
            )
        )
    if util_file is not None:
        cases.append(
            ParsedCase(
                classname=_CLASSNAME,
                name="utilization",
                status="pass",
                duration_ms=0,
                measurements=[
                    ParsedMeasurement(name=f"vivado.util.{k}", value=v, unit=u)
                    for k, v, u in _utilization_columns(util_file.data)
                ],
            )
        )
    if not cases:
        return None

    suite = ParsedSuite(
        name=SUITE_NAME,
        pass_count=sum(c.status == "pass" for c in cases),
        fail_count=sum(c.status == "fail" for c in cases),
        cases=cases,
    )
    tags: dict[str, str] = {}
    version = (log.version if log else None) or next(
        (t.tool_version for t in (impl, synth) if t and t.tool_version), None
    )
    if version:
        tags["vivado_version"] = version
    timing = impl or synth
    if timing and timing.device:
        tags["fpga_part"] = timing.device
    if timing and timing.design:
        tags["fpga_design"] = timing.design
    return suite, tags
