"""`scripts/upload_run.py --hdl-dir`: zips ADI HDL build outputs; JUnit is optional."""

import importlib.util
import io
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def _load() -> ModuleType:
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location("upload_run_hdl", SCRIPTS / "upload_run.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(SCRIPTS))


@pytest.fixture
def hdl_dir(tmp_path: Path) -> Path:
    d = tmp_path / "zed"
    d.mkdir()
    (d / "p_vivado.log").write_text("****** Vivado v2025.1 (64-bit)\n")
    (d / "timing_impl.log").write_text("Timing Summary Report\n")
    (d / "resource_utilization.csv").write_text("LUT\n1%\n")
    (d / "system_top.v").write_text("module x; endmodule\n")
    (d / "p.runs").mkdir()
    (d / "p.runs" / "runme.log").write_text("nested\n")
    return d


def test_with_hdl_outputs_zips_top_level_outputs(hdl_dir: Path) -> None:
    mod = _load()
    data = mod._with_hdl_outputs(None, hdl_dir)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert sorted(zf.namelist()) == [
            "hdl/p_vivado.log",
            "hdl/resource_utilization.csv",
            "hdl/timing_impl.log",
        ]


def test_with_hdl_outputs_merges_existing_archive(hdl_dir: Path) -> None:
    mod = _load()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("boot.log", "hi")
    data = mod._with_hdl_outputs(buf.getvalue(), hdl_dir)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert "boot.log" in zf.namelist()
        assert "hdl/timing_impl.log" in zf.namelist()


def test_with_hdl_outputs_empty_dir_is_an_error(tmp_path: Path) -> None:
    mod = _load()
    with pytest.raises(ValueError, match="no"):
        mod._with_hdl_outputs(None, tmp_path)


def test_main_uploads_without_junit(hdl_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    sent: dict[str, Any] = {}

    class FakeClient:
        def __init__(self, *a: Any, **k: Any) -> None:
            pass

        def project_exists(self, slug: str) -> bool:
            return True

        def upload_run(self, **kwargs: Any) -> dict[str, object]:
            sent.update(kwargs)
            return {"id": "r1", "status": "pending"}

    monkeypatch.setattr(mod, "PrismClient", FakeClient)
    rc = mod.main(["--hdl-dir", str(hdl_dir), "--token", "t", "--project", "p", "--run-name", "b"])
    assert rc == 0
    assert sent["junit_xml"] is None
    with zipfile.ZipFile(io.BytesIO(sent["archive_zip"])) as zf:
        assert "hdl/p_vivado.log" in zf.namelist()


def test_main_needs_some_payload(capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load()
    rc = mod.main(["--token", "t", "--project", "p", "--run-name", "b"])
    assert rc == mod.EXIT_BAD_INPUT
    assert "--hdl-dir" in capsys.readouterr().err
