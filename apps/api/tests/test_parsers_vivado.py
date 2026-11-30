from pathlib import Path

import pytest

from prism_api.models import ArtifactKind
from prism_api.parsers.detect import detect_kind
from prism_api.parsers.vivado import (
    VivadoFile,
    build_vivado_suite,
    parse_timing_report,
    parse_utilization_csv,
    parse_vivado_log,
    sniff_vivado,
)

FIX = Path(__file__).parent / "fixtures" / "vivado"


def _read(name: str) -> bytes:
    return (FIX / name).read_bytes()


# --- timing report ---------------------------------------------------------


def test_timing_impl_pass() -> None:
    t = parse_timing_report(_read("timing_impl.log"))
    assert t.device == "7z020-clg484"
    assert t.design == "system_top"
    assert t.design_state == "Routed"
    assert t.tool_version == "2025.1"
    assert t.wns == pytest.approx(0.257)
    assert t.tns == pytest.approx(0.0)
    assert t.tns_failing_endpoints == 0
    assert t.tns_total_endpoints == 50270
    assert t.whs == pytest.approx(0.025)
    assert t.ths == pytest.approx(0.0)
    assert t.ths_failing_endpoints == 0
    assert t.wpws == pytest.approx(0.264)
    assert t.tpws == pytest.approx(0.0)
    assert t.constraints_met is True
    assert t.failed is False


def test_timing_synth_not_met() -> None:
    t = parse_timing_report(_read("timing_synth.log"))
    assert t.design_state == "Synthesized"
    assert t.wns == pytest.approx(-0.475)
    assert t.tns == pytest.approx(-3.729)
    assert t.tns_failing_endpoints == 13
    assert t.constraints_met is False
    assert t.failed is True


def test_timing_impl_fail() -> None:
    t = parse_timing_report(_read("timing_impl_fail.log"))
    assert t.wns == pytest.approx(-0.312)
    assert t.tns == pytest.approx(-4.1)
    assert t.tns_failing_endpoints == 27
    assert t.failed is True


def test_timing_negative_hold_fails_even_if_text_missing() -> None:
    data = _read("timing_impl.log").replace(b"All user specified timing constraints are met.", b"")
    lines = data.decode().splitlines()
    i = next(k for k, line in enumerate(lines) if line.strip().startswith("0.257"))
    lines[i] = lines[i].replace("0.025", "-0.010", 1)
    t = parse_timing_report("\n".join(lines).encode())
    assert t.whs == pytest.approx(-0.010)
    assert t.constraints_met is None
    assert t.failed is True


def test_timing_garbage_has_no_numbers() -> None:
    t = parse_timing_report(b"not a timing report\n")
    assert t.wns is None
    assert t.failed is False


# --- build log -------------------------------------------------------------


def test_build_log_stdout_form() -> None:
    log = parse_vivado_log(_read("fmcomms2_zed_vivado.log"))
    assert log.version == "2025.1"
    assert log.is_project_build is True
    # Echoed TCL ("## ... ERROR: Timing Constraints NOT met!") must not count.
    assert log.errors == []
    assert log.timing_not_met is False
    assert len(log.critical_warnings) == 2
    assert log.critical_warnings[0].startswith("CRITICAL WARNING: [Route 35-39]")
    assert log.synth_finished is True
    assert log.impl_finished is True
    assert log.bitstream_written is True


def test_build_log_dash_log_form() -> None:
    # `vivado -log vivado.log` writes the banner as `#`-comment lines.
    log = parse_vivado_log(_read("vivado.log"))
    assert log.version == "2025.1"
    assert log.is_project_build is True


def test_build_log_timing_failure() -> None:
    log = parse_vivado_log(_read("vivado_fail_vivado.log"))
    assert log.timing_not_met is True
    assert log.errors == ["ERROR: Timing Constraints NOT met!"]


def test_library_ip_log_is_not_project_build() -> None:
    log = parse_vivado_log(_read("axi_dmac_ip.log"))
    assert log.version == "2025.1"
    assert log.is_project_build is False


def test_build_log_caps_findings() -> None:
    data = b"****** Vivado v2025.1 (64-bit)\n" + b"CRITICAL WARNING: x\n" * 50
    log = parse_vivado_log(data, findings_cap=10)
    assert log.critical_warning_count == 50
    assert len(log.critical_warnings) == 10


# --- utilization -----------------------------------------------------------


def test_utilization_csv_generic() -> None:
    u = parse_utilization_csv(_read("resource_utilization.csv"))
    assert u["lut"] == pytest.approx(31.02)
    assert u["ramb_fifo"] == pytest.approx(12.5)
    assert u["dsp48_ramb"] == pytest.approx(9.88)
    assert u["mmcm"] == 2
    assert u["pll"] == 1
    assert u["worst_setup_slack"] == pytest.approx(0.257)
    assert u["worst_hold_slack"] == pytest.approx(0.025)


def test_utilization_csv_skips_non_numeric() -> None:
    u = parse_utilization_csv(b"LUT,Name\n10%,foo\n")
    assert u == {"lut": 10.0}


# --- sniffing / detect_kind -----------------------------------------------


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("timing_impl.log", ArtifactKind.VIVADO_TIMING),
        ("timing_synth.log", ArtifactKind.VIVADO_TIMING),
        ("fmcomms2_zed_vivado.log", ArtifactKind.VIVADO_LOG),
        ("vivado.log", ArtifactKind.VIVADO_LOG),
        ("axi_dmac_ip.log", ArtifactKind.VIVADO_LOG),
        ("resource_utilization.csv", ArtifactKind.VIVADO_UTILIZATION),
    ],
)
def test_detect_kind_vivado(name: str, kind: ArtifactKind) -> None:
    data = _read(name)
    assert sniff_vivado(name, data) == kind
    assert detect_kind(name, data[:8192]) == kind


def test_dmesg_log_is_not_vivado() -> None:
    head = b"[    0.000000] Booting Linux on physical CPU 0x0\n[    0.000000] Linux version 6.1\n"
    assert sniff_vivado("boot.log", head) is None
    assert detect_kind("boot.log", head) == ArtifactKind.LOG_TEXT


def test_plain_csv_is_not_utilization() -> None:
    assert detect_kind("sine.csv", b"0.0\n0.1\n0.2\n") == ArtifactKind.WAVEFORM_CSV


# --- synthesized suite -----------------------------------------------------


def _files(*names: str) -> list[VivadoFile]:
    out = []
    for n in names:
        data = _read(n)
        kind = sniff_vivado(n, data)
        assert kind is not None
        out.append(VivadoFile(name=f"logs/{n}", kind=kind, data=data))
    return out


def _cases(suite):  # type: ignore[no-untyped-def]
    return {c.name: c for c in suite.cases}


def test_build_suite_passing_build() -> None:
    result = build_vivado_suite(
        _files(
            "fmcomms2_zed_vivado.log",
            "vivado.log",
            "axi_dmac_ip.log",
            "timing_synth.log",
            "timing_impl.log",
            "resource_utilization.csv",
        )
    )
    assert result is not None
    suite, tags = result
    assert suite.name == "vivado_build"
    cases = _cases(suite)
    assert set(cases) == {"build_log", "timing_impl", "timing_synth", "bitstream", "utilization"}
    assert all(c.classname == "vivado" for c in suite.cases)
    assert {n: c.status for n, c in cases.items()} == {
        "build_log": "pass",
        "timing_impl": "pass",
        # ADI does not gate on post-synthesis timing; the real report fails it.
        "timing_synth": "pass",
        "bitstream": "pass",
        "utilization": "pass",
    }
    assert (suite.pass_count, suite.fail_count, suite.error_count) == (5, 0, 0)

    m = {x.name: x for x in cases["timing_impl"].measurements}
    assert m["vivado.impl.wns"].value == pytest.approx(0.257)
    assert m["vivado.impl.wns"].unit == "ns"
    assert m["vivado.impl.tns_failing_endpoints"].value == 0
    synth = {x.name: x.value for x in cases["timing_synth"].measurements}
    assert synth["vivado.synth.wns"] == pytest.approx(-0.475)

    b = {x.name: x.value for x in cases["build_log"].measurements}
    assert b == {"vivado.errors": 0, "vivado.critical_warnings": 2}
    assert cases["build_log"].stdout is not None
    assert "Route 35-39" in cases["build_log"].stdout

    u = {x.name: x for x in cases["utilization"].measurements}
    assert u["vivado.util.lut"].value == pytest.approx(31.02)
    assert u["vivado.util.lut"].unit == "%"
    assert u["vivado.util.worst_setup_slack"].unit == "ns"
    assert u["vivado.util.mmcm"].unit is None

    assert tags == {
        "vivado_version": "2025.1",
        "fpga_part": "7z020-clg484",
        "fpga_design": "system_top",
    }


def test_build_suite_timing_failure() -> None:
    result = build_vivado_suite(_files("vivado_fail_vivado.log", "timing_impl_fail.log"))
    assert result is not None
    suite, _ = result
    cases = _cases(suite)
    assert cases["timing_impl"].status == "fail"
    assert "WNS -0.312 ns" in (cases["timing_impl"].failure_message or "")
    assert cases["bitstream"].status == "fail"
    assert cases["build_log"].status == "fail"
    assert cases["build_log"].failure_message == "ERROR: Timing Constraints NOT met!"
    assert suite.fail_count == 3


def test_build_suite_ignores_library_logs_only() -> None:
    assert build_vivado_suite(_files("axi_dmac_ip.log")) is None
    assert build_vivado_suite([]) is None


def test_build_suite_timing_only() -> None:
    result = build_vivado_suite(_files("timing_impl.log"))
    assert result is not None
    suite, tags = result
    assert [c.name for c in suite.cases] == ["timing_impl"]
    assert tags["vivado_version"] == "2025.1"
