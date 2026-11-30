import io
import json
import zipfile
from pathlib import Path

import pytest

from prism_api.models import ArtifactKind
from prism_api.repos.artifacts import ArtifactRepo
from prism_api.repos.logs import LogRepo
from prism_api.repos.runs import RunRepo
from prism_api.repos.suites import CaseRepo, MeasurementRepo, SuiteRepo

FIX = Path(__file__).parent / "fixtures" / "vivado"

_PASSING = (
    "fmcomms2_zed_vivado.log",
    "axi_ad9361_delay.log",
    "vivado.log",
    "axi_dmac_ip.log",
    "timing_synth.log",
    "timing_impl.log",
    "resource_utilization.csv",
)

_PYTEST_JUNIT = b"""<?xml version="1.0"?><testsuites>
<testsuite name="hw" tests="1" failures="0" time="0.1">
<testcase classname="hw" name="smoke" time="0.05"/>
</testsuite></testsuites>"""


def _login(client) -> str:
    client.post("/api/v1/auth/login", json={"email": "admin@x.com", "password": "pw"})
    csrf = client.cookies.get("prism_csrf") or ""
    client.post(
        "/api/v1/projects", json={"slug": "hdl", "name": "HDL"}, headers={"X-Prism-Csrf": csrf}
    )
    return csrf


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _archive(*names: str, rename: dict[str, str] | None = None) -> bytes:
    rename = rename or {}
    return _zip({f"logs/{rename.get(n, n)}": (FIX / n).read_bytes() for n in names})


def _upload(client, csrf, *, archive: bytes | None, junit: bytes | None = None, tags=None):
    files = {}
    if junit is not None:
        files["junit"] = ("j.xml", junit, "application/xml")
    if archive is not None:
        files["archive"] = ("a.zip", archive, "application/zip")
    meta = {"project_slug": "hdl", "name": "build", "tags": tags or {}}
    return client.post(
        "/api/v1/runs",
        files=files,
        data={"metadata": json.dumps(meta)},
        headers={"X-Prism-Csrf": csrf},
    )


def _vivado_cases(db_session, run_id):
    suites = {s.name: s for s in SuiteRepo(db_session).list_by_run(run_id)}
    suite = suites["vivado_build"]
    return suite, {c.name: c for c in CaseRepo(db_session).list_by_suite(suite.id)}


def test_build_only_upload_creates_vivado_suite(
    client, seed_admin, patch_ingest, db_session
) -> None:
    csrf = _login(client)
    resp = _upload(client, csrf, archive=_archive(*_PASSING))
    assert resp.status_code == 201, resp.text
    run_id = resp.json()["id"]

    run = RunRepo(db_session).get_by_id(run_id)
    assert run is not None
    assert run.status.value == "pass"
    assert run.junit_artifact_id is None

    suite, cases = _vivado_cases(db_session, run_id)
    assert set(cases) == {"build_log", "timing_impl", "timing_synth", "bitstream", "utilization"}
    assert suite.pass_count == 5

    m = {x.name: x for x in MeasurementRepo(db_session).list_by_case(cases["timing_impl"].id)}
    assert m["vivado.impl.wns"].value == pytest.approx(0.257)
    assert m["vivado.impl.wns"].unit == "ns"

    # Critical warnings of a passing build are kept as the case's system-out.
    outs = ArtifactRepo(db_session).list_by_owner("case", cases["build_log"].id)
    assert [a.filename for a in outs] == ["system-out.log"]

    # Vivado outputs keep their own kinds and are never parsed as boot logs.
    kinds = {
        a.filename.rsplit("/", 1)[-1]: a.kind
        for a in ArtifactRepo(db_session).list_by_owner("run", run_id)
    }
    assert kinds["timing_impl.log"] == ArtifactKind.VIVADO_TIMING
    assert kinds["fmcomms2_zed_vivado.log"] == ArtifactKind.VIVADO_LOG
    assert kinds["resource_utilization.csv"] == ArtifactKind.VIVADO_UTILIZATION
    # ...nor is ADI's IO-delay report that sits next to them.
    assert kinds["axi_ad9361_delay.log"] == ArtifactKind.LOG_TEXT
    assert LogRepo(db_session).list_by_run(run_id) == []
    assert RunRepo(db_session).runs_with_boot_log([run_id]) == set()
    detail = client.get(f"/api/v1/runs/{run_id}")
    assert detail.status_code == 200
    assert detail.json()["boot"] is None

    tags = {t.key: t.value for t in RunRepo(db_session).tags_for(run_id)}
    assert tags["vivado_version"] == "2025.1"
    assert tags["fpga_part"] == "7z020-clg484"
    assert tags["fpga_design"] == "system_top"


def test_failing_timing_fails_run(client, seed_admin, patch_ingest, db_session) -> None:
    csrf = _login(client)
    archive = _archive(
        "vivado_fail_vivado.log",
        "timing_impl_fail.log",
        rename={
            "vivado_fail_vivado.log": "p_vivado.log",
            "timing_impl_fail.log": "timing_impl.log",
        },
    )
    resp = _upload(client, csrf, archive=archive)
    assert resp.status_code == 201, resp.text
    run_id = resp.json()["id"]
    run = RunRepo(db_session).get_by_id(run_id)
    assert run is not None
    assert run.status.value == "fail"
    _, cases = _vivado_cases(db_session, run_id)
    assert cases["timing_impl"].status.value == "fail"
    assert cases["bitstream"].status.value == "fail"


def test_user_tags_are_not_overwritten(client, seed_admin, patch_ingest, db_session) -> None:
    csrf = _login(client)
    resp = _upload(client, csrf, archive=_archive("timing_impl.log"), tags={"fpga_part": "custom"})
    run_id = resp.json()["id"]
    tags = {t.key: t.value for t in RunRepo(db_session).tags_for(run_id)}
    assert tags["fpga_part"] == "custom"
    assert tags["vivado_version"] == "2025.1"


def test_vivado_suite_added_next_to_junit(client, seed_admin, patch_ingest, db_session) -> None:
    csrf = _login(client)
    resp = _upload(client, csrf, junit=_PYTEST_JUNIT, archive=_archive("timing_impl_fail.log"))
    run_id = resp.json()["id"]
    names = {s.name for s in SuiteRepo(db_session).list_by_run(run_id)}
    assert names == {"hw", "vivado_build"}
    run = RunRepo(db_session).get_by_id(run_id)
    assert run is not None
    assert run.status.value == "mixed"


def test_upload_without_junit_or_archive_is_rejected(client, seed_admin, patch_ingest) -> None:
    csrf = _login(client)
    resp = _upload(client, csrf, archive=None)
    assert resp.status_code == 422


def test_archive_only_without_build_outputs_is_error(
    client, seed_admin, patch_ingest, db_session
) -> None:
    csrf = _login(client)
    resp = _upload(client, csrf, archive=_zip({"notes.txt": b"hello\n"}))
    assert resp.status_code == 201, resp.text
    run = RunRepo(db_session).get_by_id(resp.json()["id"])
    assert run is not None
    assert run.status.value == "error"


def test_wns_trend(client, seed_admin, patch_ingest) -> None:
    csrf = _login(client)
    _upload(client, csrf, archive=_archive("timing_impl.log"))
    resp = client.get("/api/v1/projects/hdl/measurements/vivado.impl.wns/trend")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "0.257" in json.dumps(body)


def test_boot_log_beside_build_dir_is_still_parsed(
    client, seed_admin, patch_ingest, db_session
) -> None:
    csrf = _login(client)
    boot = b"[    0.000000] Linux version 6.1.0-g1234567 (gcc)\n[    1.0] ad9361 probe failed\n"
    archive = _zip(
        {
            "hdl/timing_impl.log": (FIX / "timing_impl.log").read_bytes(),
            "hdl/axi_ad9361_delay.log": (FIX / "axi_ad9361_delay.log").read_bytes(),
            "boot_logs/boot.log": boot,
        }
    )
    run_id = _upload(client, csrf, archive=archive).json()["id"]
    sources = [r.source for r in LogRepo(db_session).list_by_run(run_id)]
    assert sources == ["boot.log"]


def test_empty_junit_status_unchanged(client, seed_admin, patch_ingest, db_session) -> None:
    # A JUnit with no suites was MIXED before build-only uploads existed; keep it.
    csrf = _login(client)
    resp = _upload(client, csrf, junit=b'<?xml version="1.0"?><testsuites/>', archive=None)
    run = RunRepo(db_session).get_by_id(resp.json()["id"])
    assert run is not None
    assert run.status.value == "mixed"


def test_build_only_runs_on_read_paths(client, seed_admin, patch_ingest) -> None:
    """Build-only runs (no JUnit artifact) must work on every run read path."""
    csrf = _login(client)
    a = _upload(client, csrf, archive=_archive(*_PASSING)).json()["id"]
    b = _upload(client, csrf, archive=_archive("timing_impl_fail.log")).json()["id"]

    assert client.get(f"/api/v1/runs/{a}").status_code == 200
    listing = client.get("/api/v1/runs", params={"project": "hdl"})
    assert listing.status_code == 200
    assert {r["id"] for r in listing.json()} == {a, b}
    assert not any(r["has_boot_log"] for r in listing.json())

    for url in (
        f"/api/v1/runs/{a}/report.pdf",
        f"/api/v1/runs/report.pdf?runs={a},{b}",
        f"/api/v1/compare/report.pdf?runs={a},{b}",
    ):
        resp = client.get(url)
        assert resp.status_code == 200, (url, resp.text[:200])
        assert resp.content.startswith(b"%PDF"), url

    compare = client.post(
        "/api/v1/compare", json={"run_ids": [a, b]}, headers={"X-Prism-Csrf": csrf}
    )
    assert compare.status_code == 200, compare.text

    export = client.get("/api/v1/projects/hdl/export.csv")
    assert export.status_code == 200
    assert "vivado.impl.wns" in export.text
