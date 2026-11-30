# Design: parse ADI HDL / Vivado build and timing outputs

Date: 2026-11-30

## Context

Prism should understand the output that the **ADI HDL build flow** (`make` in `hdl/projects/<proj>/<carrier>`) already writes. The build flows themselves stay unchanged. Three goals were chosen:

1. **Track timing numbers.** WNS/TNS/WHS/THS and utilization become measurements, so they trend across builds and can be spec-gated.
2. **Triage build problems.** Show ERROR / CRITICAL WARNING lines, the Vivado version and the part.
3. **Affect pass/fail.** Failed timing or a build error fails the run.

**Today these files are misread.** Every run-level `.log`/`.txt` goes through the boot/dmesg parser (`parsers/logs.py::parse_log`). As a result, `<proj>_vivado.log` and `timing_impl.log` count as boot logs: each `ERROR:`/`WARNING:` gets tallied into the run's **boot summary** and `has_boot_log`. Separately, `resource_utilization.csv` would be detected as a waveform CSV.

**Real ADI outputs** (verified on `~/dev/hdl/projects/fmcomms2/zed`, Vivado 2025.1, `adi_project_xilinx.tcl`):

| File | Written by | Content anchor |
|---|---|---|
| `<proj>_vivado.log` (+ duplicate `vivado.log`) | make, `-log` | banner `****** Vivado v2025.1 (64-bit)`, `source system_project.tcl` |
| `timing_synth.log`, `timing_impl.log` | `report_timing_summary` (`.log` extension!) | header `\| Command : report_timing_summary`, `\| Device : 7z020-clg484`, `Design Timing Summary` table, `All user specified timing constraints are met.` |
| `resource_utilization.csv` | only when `ADI_GENERATE_UTILIZATION` is set | 2-line CSV: header row (…, `MMCM*,PLL*,Worst_Setup_Slack,Worst_Hold_Slack`) then a value row |
| `<lib>_ip.log`, `<ip>.log` | library builds | Vivado banner, but sources `<lib>_ip.tcl`. These are **not** the project build log |

Things in the real log that the parser must handle:

- Vivado echoes the TCL it sources with `#`/`##` prefixes. That puts lines like `##     return -code error [format "ERROR: Timing Constraints NOT met!"]` into every log. Echo lines must be ignored.
- A passing build (WNS 0.257) still contains `CRITICAL WARNING: [Route 35-39] The design did not meet timing…` from an intermediate pass. Critical warnings therefore must not decide timing.
- `write_bitstream completed successfully` and `impl_1 finished` do appear in `_vivado.log`, because `wait_on_run` tails the run logs. On a timing failure, ADI still writes a bitstream (`system_top_bad_timing.*`) and then raises the unprefixed `ERROR: Timing Constraints NOT met!`.

## Approaches

- **A. Server-side parser plus a synthesized `vivado_build` suite (chosen).** Prism detects ADI outputs by content, parses them, and creates a suite of real test cases with measurements. Run status, specs, trends, regressions, CSV/PDF, and the matrix all work through the existing pipeline. Very little new UI is needed.
- B. A Vivado panel with no test cases. Rejected: measurements need a `case_id`, and run pass/fail comes from suites, so this needs schema changes plus new UI.
- C. A client-side converter (a script turns the build directory into JUnit + measurements). Rejected: the user said *Prism* should parse the output, and the parsing would live outside the server.

## Design

### Detection: `parsers/detect.py`

- Add three `ArtifactKind`s: `VIVADO_LOG = "vivado_log"`, `VIVADO_TIMING = "vivado_timing"`, `VIVADO_UTILIZATION = "vivado_utilization"`. The column is `String(32)` with a non-native enum, so **no migration** is needed.
- New `parsers/vivado.py::sniff_vivado(filename, data) -> ArtifactKind | None`. It is called from `detect_kind` **before** the `.xml`/`.csv`/`.log` extension branches, and it receives **more than the current 512-byte head**:
  - In `ingest.py`, pass `data[:8192]` instead of `data[:512]`. The timing header sits around byte 500.
  - Timing: `Command      : report_timing_summary` or `Timing Summary Report`.
  - Vivado log: the `****** Vivado v` banner.
  - Utilization: a `.csv` whose header contains `Worst_Setup_Slack` or a `LUT` column, matched generically.

### Parsing: `parsers/vivado.py` (pure functions, unit-tested)

**`parse_timing_report(data) -> TimingSummary`**
- Fields: `device`, `design`, `tool_version`, `design_state` (from the `|` header), and WNS/TNS/WHS/THS/WPWS/TPWS with failing/total endpoints (from the row after the `Design Timing Summary` dashes).
- `constraints_met` comes from the `All user specified timing constraints are met.` / `Timing constraints are not met.` text.
- Failure rule: not met, **or** WNS < 0, WHS < 0, or WPWS < 0.

**`parse_vivado_log(data) -> VivadoBuildLog`**
- Fields: `version` (banner), `is_project_build` (`source system_project.tcl` present), and `errors` / `critical_warnings` (unprefixed lines starting `ERROR:` / `CRITICAL WARNING:`; lines starting `#` are skipped).
- Also: `synth_finished` (`synth_1 finished`), `impl_finished` (`impl_1 finished`), `bitstream_written` (`write_bitstream completed successfully`), `timing_not_met` (an unprefixed `ERROR: Timing Constraints NOT met`).
- Findings are capped like `DEFAULT_FINDINGS_CAP`.

**`parse_utilization_csv(data) -> dict[str, float]`**
- Generic: zip the header row with the value row and keep the numeric values. Percent and `*` suffixes are stripped; the column name is slugified.
- Do not hard-code columns. No real sample exists locally, so the fixture is built from the `report_failfast -csv -transpose` format plus the ADI appended columns.

### Ingest: `ingest.py`

1. **Collect, don't parse yet.** In the archive loop, remember the bytes of artifacts whose kind is `VIVADO_*`. These kinds are no longer `LOG_TEXT`, so they skip `parse_log` automatically. That fixes the boot-summary misattribution and `runs_with_boot_log`.
2. **Choose sources after the loop.**
   - Build log: the first `VIVADO_LOG` with `is_project_build`, preferring `*_vivado.log` over the duplicate `vivado.log`. Library `_ip.log`s are ignored.
   - Timing: files named `timing_impl*` vs `timing_synth*`, or `Design State : Routed` vs `Synthesized`.
   - Utilization: the first `VIVADO_UTILIZATION`.
3. **`_record_vivado_build(...)`** creates a suite named `vivado_build`. Only cases with a source file are created:

| case | status | measurements / content |
|---|---|---|
| `build_log` | fail if any non-echo `ERROR:` lines, else pass | `vivado.errors`, `vivado.critical_warnings` (counts). `failure_message` is the first error. `failure_trace` lists errors + CRITICAL WARNINGs. The CW list also goes to `system-out` so a passing case still shows it |
| `timing_impl` | fail per the rule above | `vivado.impl.wns/tns/whs/ths/wpws` (ns), `vivado.impl.tns_failing_endpoints`, `…ths_failing_endpoints` |
| `timing_synth` | always pass (ADI doesn't gate on synth timing) | `vivado.synth.wns/tns/whs/ths` |
| `bitstream` | pass if `bitstream_written` and not `timing_not_met`; fail otherwise | none |
| `utilization` | pass | `vivado.util.<column>` for each numeric column |

   - Suite counts are computed from these cases. The step is best-effort inside a `session.begin_nested()` savepoint, mirroring the `parse_log` and genalyzer handling. A parse failure is logged and never fails ingest.
   - Measurements are written with `spec_min/max=None`, so project specs apply by name (e.g. a spec `vivado.impl.wns >= 0`).
4. **Run status.** Add the synthesized `ParsedSuite`-equivalent counts to `_derive_run_status` input, so timing failure gives a run status of FAIL or MIXED.
5. **Tags (my call).** If they are not already set, add run tags `vivado_version`, `fpga_part`, `fpga_design` from the parsed headers. They then appear in run filters and the matrix with no UI work.

### Upload without JUnit (my call; not asked for, strike it if unwanted)

Nothing ships these files to Prism today, and a pure build has no JUnit.

- `routers/runs.py`: `junit` becomes `File(default=None)`. Reject with 422 if both `junit` and `archive` are missing.
- `ingest.py`: if `junit_xml` is empty, skip storing/parsing JUnit (`set_junit_artifact` is not called) and start with `parsed_suites = []`.
  - If the archive produced no Vivado suite either, the run status is `ERROR`, as with an unparsable JUnit today.
  - `IngestInputs.junit_xml: bytes | None`. The Celery task / `enqueue_ingest` must carry `None` through (check `worker/tasks.py` for the storage-key handoff).
- `scripts/upload_run.py` (stdlib only): make the `junit` positional optional (`nargs="?"`), and add `--hdl-dir PATH`. It zips the top-level `*.log`/`*.csv` files of an ADI project directory, using stdlib `zipfile`, as the archive. Only `junit` is sent when given.
- Caveat to note in the docs: attaching Vivado outputs to a run that also has pytest JUnit produces the multi-suite shape (CLAUDE.md: dashboard assumes one suite). No current flow does this, so it is documented and not designed for.

### Web: `apps/web`

- `kind` is typed as `string`, so the new kinds render in the artifact list as downloadable files. At implementation, check whether the text-preview path keys on `log_text`. If it does, extend it to `vivado_log` / `vivado_timing` so the reports are viewable inline.
- Suite, case, failure-trace and measurement display, plus trends and specs, need no changes.

### Docs

- New how-to `docs/source/how-to/vivado-build-logs.md`: which ADI files are recognised, recommended env flags (`ADI_GENERATE_UTILIZATION=1` for utilization), measurement names, an example spec, and the `upload_run.py --hdl-dir` usage. Add it to the toctree.

