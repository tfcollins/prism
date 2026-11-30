# Track Vivado builds (ADI HDL)

Prism understands the files the
[ADI HDL](https://github.com/analogdevicesinc/hdl) `make` flow leaves in a
project directory. Upload them with a run and Prism turns them into a
`vivado_build` test suite. Timing and utilization numbers become measurements,
so they trend across builds and can be gated with specs. Build errors and
failed timing fail the run.

## What is recognised

Prism detects these files by their **contents**, not their names. ADI writes its
timing reports with a `.log` extension.

| File | Produced by | Becomes |
|---|---|---|
| `<project>_vivado.log`, `vivado.log` | every build | `build_log` and `bitstream` cases |
| `timing_impl.log` | every build (`report_timing_summary` after route) | `timing_impl` case |
| `timing_synth.log` | every build (after synthesis) | `timing_synth` case |
| `resource_utilization.csv` | only with `ADI_GENERATE_UTILIZATION=1` | `utilization` case |

IP-library logs (`<lib>_ip.log`) are stored but ignored. Other text files in
the same archive directory as a project build (for example ADI's
`axi_ad9361_delay.log` IO-delay report) are stored but not parsed as boot logs.
Keep boot logs in a separate directory, such as `boot_logs/`. When both
`<project>_vivado.log` and its `vivado.log` twin are uploaded, only one
`build_log` case is created.

Set `ADI_GENERATE_UTILIZATION=1` in the build environment if you want
utilization numbers. Nothing else in the build flow needs to change.

## Cases and pass/fail

| Case | Fails when |
|---|---|
| `build_log` | the log has an `ERROR:` line. Echoed TCL (`#`/`##` lines) is ignored. |
| `timing_impl` | Vivado reports *Timing constraints are not met*, or WNS, WHS or WPWS is negative |
| `timing_synth` | never. ADI does not gate on post-synthesis timing, so it is recorded only. |
| `bitstream` | `write_bitstream` did not complete, or the flow raised `Timing Constraints NOT met!` (ADI still writes `system_top_bad_timing.bit`) |
| `utilization` | never |

A failing case fails the run, the same way a failing pytest case does. CRITICAL
WARNINGs never fail a case. They are counted, and listed in the `build_log`
case's output.

## Measurements

| Name | Unit |
|---|---|
| `vivado.impl.wns`, `.tns`, `.whs`, `.ths`, `.wpws`, `.tpws` | ns |
| `vivado.impl.tns_failing_endpoints`, `.ths_failing_endpoints`, `.tpws_failing_endpoints` | count |
| `vivado.synth.*` | same set as `vivado.impl.*` |
| `vivado.errors`, `vivado.critical_warnings` | count |
| `vivado.util.<column>`, e.g. `vivado.util.lut`, `vivado.util.ramb_fifo` | % (slack columns in ns) |

These are ordinary measurements, so trends, regressions, CSV/PDF export and
specs all work. For example, to require some setup-timing margin, add a project
spec `vivado.impl.wns` with a minimum of `0.1`. See
{doc}`record-measurements`.

Prism also tags the run with `vivado_version`, `fpga_part` and `fpga_design`.
It skips any tag the uploader already set.

## Uploading a build

A build has no JUnit file. Point `upload_run.py` at the project directory, and
it zips the top-level `*.log`, `*.csv` and `*.rpt` files:

```bash
python3 scripts/upload_run.py --hdl-dir hdl/projects/fmcomms2/zed \
  --project hdl-builds --run-name "fmcomms2-zed-$CI_JOB_ID" \
  --tag sha=$GIT_SHA --wait
```

Over raw HTTP, `POST /api/v1/runs` accepts an `archive` without a `junit` part.
At least one of the two is required.

```{note}
You can also add build outputs to the archive of a run that has its own
pytest JUnit. Prism then adds `vivado_build` as a second suite on that run.
The project dashboard is designed around one suite per run, so prefer uploading
builds as their own runs.
```
