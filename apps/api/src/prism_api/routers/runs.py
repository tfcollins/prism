"""Run upload + read endpoints."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from prism_api.config import Settings
from prism_api.deps import csrf_protect, current_user, get_settings_dep, session_dep
from prism_api.models.run import RunStatus
from prism_api.models.spec import SpecDefinition
from prism_api.models.user import User
from prism_api.reports.combined_report import (
    CombinedCaseRow,
    CombinedMeasurementRow,
    CombinedRunSummary,
    build_combined_report_pdf,
)
from prism_api.reports.run_report import (
    ReportCase,
    ReportMeasurement,
    RunReport,
    build_run_report_pdf,
)
from prism_api.repos.artifacts import ArtifactRepo
from prism_api.repos.audit import AuditRepo
from prism_api.repos.logs import LogRepo
from prism_api.repos.projects import ProjectRepo
from prism_api.repos.runs import RunRepo
from prism_api.repos.specs import SpecRepo
from prism_api.repos.suites import CaseRepo, MeasurementRepo, SuiteRepo
from prism_api.schemas.artifact import ArtifactOut
from prism_api.schemas.case import measurement_margin
from prism_api.schemas.log import FindingOut, LogReportOut, commit_url
from prism_api.schemas.run import (
    CreateRunMetadata,
    FailedCase,
    RunDetail,
    RunListItem,
    RunOut,
    RunTagCreate,
    RunTagOut,
    RunTagUpdate,
    SetCalibrationRequest,
    SuiteSummary,
)
from prism_api.schemas.spec import resolve_spec
from prism_api.services.boot_summary import build_boot_summary
from prism_api.services.run_commit import run_commit
from prism_api.services.run_provenance import recover_provenance
from prism_api.storage import ObjectStorage, build_storage
from prism_api.worker.tasks import run_ingest

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


def enqueue_ingest(
    run_id: str,
    junit_bytes: bytes | None,
    archive_bytes: bytes | None,
    storage: ObjectStorage,
) -> None:
    """Upload payloads to S3 then dispatch the Celery task with keys (JSON-serializer safe)."""
    junit_key = storage.put_raw(junit_bytes, filename="junit.xml") if junit_bytes else None
    archive_key = storage.put_raw(archive_bytes, filename="archive.zip") if archive_bytes else None
    run_ingest.delay(run_id, junit_key, archive_key)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=RunOut)
async def upload_run(
    metadata: str = Form(...),
    junit: UploadFile | None = File(default=None),
    archive: UploadFile | None = File(default=None),
    current: User = Depends(current_user),
    _csrf: None = Depends(csrf_protect),
    settings: Settings = Depends(get_settings_dep),
    session: Session = Depends(session_dep),
) -> RunOut:
    # A run needs results: a JUnit file, or an archive (e.g. ADI HDL build outputs
    # that ingest turns into a `vivado_build` suite).
    if junit is None and archive is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "upload needs a junit file, an archive, or both"
        )

    # 1) Parse metadata JSON
    try:
        meta = CreateRunMetadata.model_validate(json.loads(metadata))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"invalid metadata: {exc}"
        ) from exc

    # 2) Resolve project
    project = ProjectRepo(session).get_by_slug(meta.project_slug)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"project '{meta.project_slug}' not found")

    # 3) Create run row
    runs = RunRepo(session)
    run = runs.create(
        project_id=project.id,
        name=meta.name,
        status=RunStatus.PENDING,
        created_by=current.id,
    )
    run.started_at = meta.started_at
    run.ci = meta.ci.model_dump(exclude_unset=True) if meta.ci is not None else None
    run.hardware = (
        meta.hardware.model_dump(exclude_unset=True) if meta.hardware is not None else None
    )
    for k, v in meta.tags.items():
        runs.add_tag(run.id, k, v)
    AuditRepo(session).record(
        user_id=current.id,
        action="run.upload",
        project_id=project.id,
        target_type="run",
        target_id=run.id,
        detail={"name": meta.name},
    )
    # Commit before dispatching: the Celery worker runs in another process and
    # must see the run row, otherwise ingest races the request's commit and the
    # run is stranded as "pending".
    session.commit()

    # 4) Read payloads
    junit_bytes = await junit.read() if junit is not None else None
    archive_bytes = await archive.read() if archive is not None else None

    # 5) Run ingest (inline seam for tests; in prod dispatches to Celery worker)
    storage = build_storage(settings)
    storage.ensure_bucket()
    enqueue_ingest(run.id, junit_bytes, archive_bytes, storage)

    # 6) Respond with the current run state (status may be set by synchronous ingest in tests)
    session.refresh(run)
    tags = runs.tags_for(run.id)
    return RunOut(
        id=run.id,
        project_id=run.project_id,
        name=run.name,
        status=run.status.value,
        started_at=run.started_at,
        finished_at=run.finished_at,
        junit_artifact_id=run.junit_artifact_id,
        tags=[RunTagOut(key=t.key, value=t.value) for t in tags],
        ci=run.ci,
        hardware=run.hardware,
    )


@router.get("", response_model=list[RunListItem])
def list_runs(
    project: str = Query(..., description="Project slug"),
    status_: str | None = Query(default=None, alias="status"),
    tag_key: str | None = Query(default=None),
    tag_value: str | None = Query(default=None),
    kernel_commit: str | None = Query(default=None),
    hdl_commit: str | None = Query(default=None),
    q: str | None = Query(
        default=None, description="Substring of run name, any tag value, or commit sha"
    ),
    limit: int = Query(default=50, ge=1, le=500),
    _: User = Depends(current_user),
    session: Session = Depends(session_dep),
) -> list[RunListItem]:
    proj = ProjectRepo(session).get_by_slug(project)
    if proj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"project '{project}' not found")
    runs = RunRepo(session)
    suites_repo = SuiteRepo(session)
    items = runs.list_with_filters(
        project_id=proj.id,
        status=status_,
        tag_key=tag_key,
        tag_value=tag_value,
        kernel_commit=kernel_commit,
        hdl_commit=hdl_commit,
        q=q.strip() if q and q.strip() else None,
        limit=limit,
    )
    ids = [r.id for r in items]
    fig_ids = runs.runs_with_figures(ids)
    boot_ids = runs.runs_with_boot_log(ids)
    term_ids = runs.runs_with_terminal_log(ids)
    result: list[RunListItem] = []
    for r in items:
        counts = runs.aggregate_counts_by_run(r.id)
        tags = runs.tags_for(r.id)
        suites = suites_repo.list_by_run(r.id)
        commit, commit_link = run_commit(r.ci, {t.key: t.value for t in tags})
        result.append(
            RunListItem(
                id=r.id,
                project_id=r.project_id,
                name=r.name,
                status=r.status.value,
                started_at=r.started_at,
                finished_at=r.finished_at,
                created_at=r.created_at,
                suite_names=[s.name for s in suites],
                tags=[RunTagOut(key=t.key, value=t.value) for t in tags],
                has_figures=r.id in fig_ids,
                has_boot_log=r.id in boot_ids,
                has_terminal_log=r.id in term_ids,
                commit=commit,
                commit_url=commit_link,
                **counts,
            )
        )
    return result


_MAX_REPORT_RUNS = 50


# NOTE: declared before `GET /{run_id}` so the literal `/report.pdf` path is
# matched first (otherwise it would bind to run_id="report.pdf").
@router.get("/report.pdf")
def combined_report(
    runs: str = Query(..., description="Comma-separated run ids"),
    _: User = Depends(current_user),
    session: Session = Depends(session_dep),
) -> Response:
    """Combined test-results report (flat Run-column tables) for the given runs."""
    run_ids = [r for r in runs.split(",") if r]
    if not run_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "no run ids provided")
    if len(run_ids) > _MAX_REPORT_RUNS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"too many runs (max {_MAX_REPORT_RUNS})")

    runs_repo = RunRepo(session)
    suites_repo = SuiteRepo(session)
    cases_repo = CaseRepo(session)
    meas_repo = MeasurementRepo(session)
    project_repo = ProjectRepo(session)
    spec_repo = SpecRepo(session)

    summaries: list[CombinedRunSummary] = []
    case_rows: list[CombinedCaseRow] = []
    measurement_rows: list[CombinedMeasurementRow] = []
    project_names: list[str] = []
    seen_projects: set[str] = set()
    spec_maps: dict[str, dict[str, SpecDefinition]] = {}

    for run_id in run_ids:
        run = runs_repo.get_by_id(run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"run {run_id} not found")

        if run.project_id not in seen_projects:
            seen_projects.add(run.project_id)
            proj = project_repo.get_by_id(run.project_id)
            project_names.append(proj.name if proj is not None else run.project_id)

        counts = runs_repo.aggregate_counts_by_run(run.id)
        summaries.append(
            CombinedRunSummary(
                run_name=run.name,
                status=run.status.value,
                pass_count=counts["pass_count"],
                fail_count=counts["fail_count"],
            )
        )

        for suite in suites_repo.list_by_run(run.id):
            for case in cases_repo.list_by_suite(suite.id):
                case_rows.append(
                    CombinedCaseRow(
                        run_name=run.name,
                        suite=suite.name,
                        case=case.name,
                        status=case.status.value,
                    )
                )

        if run.project_id not in spec_maps:
            spec_maps[run.project_id] = spec_repo.map_for_project(run.project_id)
        spec_map = spec_maps[run.project_id]
        for m in meas_repo.list_by_run(run.id):
            ps = spec_map.get(m.name)
            smin, smax = resolve_spec(
                m.spec_min,
                m.spec_max,
                ps.spec_min if ps else None,
                ps.spec_max if ps else None,
            )
            margin = measurement_margin(m.value, smin, smax)
            measurement_rows.append(
                CombinedMeasurementRow(
                    run_name=run.name,
                    name=m.name,
                    value=m.value,
                    unit=m.unit,
                    spec_min=smin,
                    spec_max=smax,
                    margin=margin,
                    in_spec=None if margin is None else margin >= 0,
                )
            )

    pdf_bytes = build_combined_report_pdf(
        project_names=project_names,
        summaries=summaries,
        case_rows=case_rows,
        measurement_rows=measurement_rows,
        generated_at=datetime.now(UTC),
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="combined-report.pdf"'},
    )


@router.get("/{run_id}", response_model=RunDetail)
def get_run(
    run_id: str,
    _: User = Depends(current_user),
    session: Session = Depends(session_dep),
    settings: Settings = Depends(get_settings_dep),
) -> RunDetail:
    runs = RunRepo(session)
    run = runs.get_by_id(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    suites = [
        SuiteSummary(
            id=s.id,
            name=s.name,
            pass_count=s.pass_count,
            fail_count=s.fail_count,
            error_count=s.error_count,
            skip_count=s.skip_count,
            duration_ms=s.duration_ms,
        )
        for s in SuiteRepo(session).list_by_run(run.id)
    ]
    tags = [RunTagOut(key=t.key, value=t.value) for t in runs.tags_for(run.id)]
    project = ProjectRepo(session).get_by_id(run.project_id)
    cal = runs.get_by_id(run.calibration_run_id) if run.calibration_run_id else None
    boot = build_boot_summary(LogRepo(session), run.id, settings, run.project_id)
    ci, hardware = recover_provenance(
        run, session=session, storage=build_storage(settings), tags={t.key: t.value for t in tags}
    )
    commit, commit_link = run_commit(ci, {t.key: t.value for t in tags})
    return RunDetail(
        id=run.id,
        project_id=run.project_id,
        project_slug=project.slug if project else None,
        name=run.name,
        status=run.status.value,
        started_at=run.started_at,
        finished_at=run.finished_at,
        junit_artifact_id=run.junit_artifact_id,
        calibration_run_id=run.calibration_run_id,
        calibration_run_name=cal.name if cal else None,
        tags=tags,
        suites=suites,
        boot=boot,
        ci=ci,
        hardware=hardware,
        commit=commit,
        commit_url=commit_link,
        failures=_failed_cases(session, run.id),
    )


_MAX_FAILURES = 100


def _failed_cases(session: Session, run_id: str) -> list[FailedCase]:
    """Failed/errored cases of a run, in suite order (capped)."""
    rows = CaseRepo(session).failed_for_run(run_id, limit=_MAX_FAILURES)
    return [
        FailedCase(
            id=case.id,
            suite_name=suite_name,
            classname=case.classname,
            name=case.name,
            status=case.status.value,
            failure_message=case.failure_message,
        )
        for case, suite_name in rows
    ]


@router.get("/{run_id}/logs", response_model=list[LogReportOut])
def get_run_logs(
    run_id: str,
    _: User = Depends(current_user),
    settings: Settings = Depends(get_settings_dep),
    session: Session = Depends(session_dep),
) -> list[LogReportOut]:
    runs = RunRepo(session)
    if runs.get_by_id(run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    repo = LogRepo(session)
    out: list[LogReportOut] = []
    for r in repo.list_by_run(run_id):
        out.append(
            LogReportOut(
                source=r.source,
                artifact_id=r.artifact_id,
                kernel_version=r.kernel_version,
                board=r.board,
                kernel_commit=r.kernel_commit,
                hdl_commit=r.hdl_commit,
                kernel_commit_url=commit_url(settings.kernel_repo_url, r.kernel_commit),
                hdl_commit_url=commit_url(settings.hdl_repo_url, r.hdl_commit),
                error_count=r.error_count,
                warn_count=r.warn_count,
                has_panic=r.has_panic,
                findings=[
                    FindingOut(severity=f.severity, line_no=f.line_no, text=f.text)
                    for f in repo.findings_for(r.id)
                ],
            )
        )
    return out


@router.patch("/{run_id}/calibration", response_model=RunDetail)
def set_calibration(
    run_id: str,
    body: SetCalibrationRequest,
    user: User = Depends(current_user),
    __: None = Depends(csrf_protect),
    session: Session = Depends(session_dep),
    settings: Settings = Depends(get_settings_dep),
) -> RunDetail:
    runs = RunRepo(session)
    run = runs.get_by_id(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    cal_id = body.calibration_run_id
    if cal_id is not None:
        if cal_id == run_id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "a run cannot calibrate itself")
        cal = runs.get_by_id(cal_id)
        if cal is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "calibration run not found")
        if cal.project_id != run.project_id:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "calibration run must be in the same project"
            )
    runs.set_calibration_run(run_id, cal_id)
    AuditRepo(session).record(
        user_id=user.id,
        action="run.set_calibration",
        project_id=run.project_id,
        target_type="run",
        target_id=run_id,
        detail={"calibration_run_id": cal_id},
    )
    session.commit()
    return get_run(run_id, user, session, settings)


@router.get("/{run_id}/artifacts", response_model=list[ArtifactOut])
def list_run_artifacts(
    run_id: str,
    _: User = Depends(current_user),
    session: Session = Depends(session_dep),
) -> list[ArtifactOut]:
    """Return all run-scoped artifacts (boot.log, dmesg_*, iio_info.txt, etc.).

    Per-case artifacts are reachable via /api/v1/cases/{id}; this endpoint
    is the parallel for run-scoped owners.
    """
    runs = RunRepo(session)
    if runs.get_by_id(run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    arts = ArtifactRepo(session).list_by_owner("run", run_id)
    return [
        ArtifactOut(
            id=a.id,
            owner_type=a.owner_type,
            owner_id=a.owner_id,
            kind=a.kind.value,
            filename=a.filename,
            size_bytes=a.size_bytes,
            content_hash=a.content_hash,
        )
        for a in arts
    ]


@router.get("/{run_id}/report.pdf")
def run_report(
    run_id: str,
    _: User = Depends(current_user),
    session: Session = Depends(session_dep),
) -> Response:
    runs = RunRepo(session)
    run = runs.get_by_id(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    project = ProjectRepo(session).get_by_id(run.project_id)
    counts = runs.aggregate_counts_by_run(run.id)
    tags = {t.key: t.value for t in runs.tags_for(run.id)}

    spec_map = SpecRepo(session).map_for_project(run.project_id)
    measurements: list[ReportMeasurement] = []
    for m in MeasurementRepo(session).list_by_run(run.id):
        ps = spec_map.get(m.name)
        smin, smax = resolve_spec(
            m.spec_min, m.spec_max, ps.spec_min if ps else None, ps.spec_max if ps else None
        )
        margin = measurement_margin(m.value, smin, smax)
        measurements.append(
            ReportMeasurement(
                name=m.name,
                value=m.value,
                unit=m.unit,
                spec_min=smin,
                spec_max=smax,
                in_spec=None if margin is None else margin >= 0,
                margin=margin,
            )
        )

    cases: list[ReportCase] = []
    for suite in SuiteRepo(session).list_by_run(run.id):
        for case in CaseRepo(session).list_by_suite(suite.id):
            cases.append(
                ReportCase(
                    suite=suite.name,
                    classname=case.classname,
                    name=case.name,
                    status=case.status.value,
                )
            )

    junit_sha: str | None = None
    if run.junit_artifact_id:
        art = ArtifactRepo(session).get_by_id(run.junit_artifact_id)
        junit_sha = art.content_hash if art else None

    pdf_bytes = build_run_report_pdf(
        RunReport(
            run_name=run.name,
            project_name=project.name if project else run.project_id,
            status=run.status.value,
            tags=tags,
            pass_count=counts["pass_count"],
            fail_count=counts["fail_count"],
            measurements=measurements,
            cases=cases,
            junit_sha=junit_sha,
        )
    )
    filename = f"{run.name}-report.pdf".replace("/", "_").replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/{run_id}/tags", response_model=RunTagOut, status_code=status.HTTP_201_CREATED)
def add_run_tag(
    run_id: str,
    body: RunTagCreate,
    user: User = Depends(current_user),
    __: None = Depends(csrf_protect),
    session: Session = Depends(session_dep),
) -> RunTagOut:
    runs = RunRepo(session)
    run = runs.get_by_id(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    if runs.get_tag(run_id, body.key) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "tag already exists; use PUT to change it")
    tag = runs.create_tag(run_id, body.key, body.value)
    AuditRepo(session).record(
        user_id=user.id,
        action="run.tag.add",
        project_id=run.project_id,
        target_type="run",
        target_id=run_id,
        detail={"key": tag.key, "value": tag.value},
    )
    session.commit()
    return RunTagOut(key=tag.key, value=tag.value)


@router.put("/{run_id}/tags/{key}", response_model=RunTagOut)
def update_run_tag(
    run_id: str,
    key: str,
    body: RunTagUpdate,
    user: User = Depends(current_user),
    __: None = Depends(csrf_protect),
    session: Session = Depends(session_dep),
) -> RunTagOut:
    runs = RunRepo(session)
    run = runs.get_by_id(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    existing = runs.get_tag(run_id, key)
    if existing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tag not found")
    old_value = existing.value
    runs.update_tag(run_id, key, body.value)
    AuditRepo(session).record(
        user_id=user.id,
        action="run.tag.update",
        project_id=run.project_id,
        target_type="run",
        target_id=run_id,
        detail={"key": key, "old_value": old_value, "new_value": body.value},
    )
    session.commit()
    return RunTagOut(key=key, value=body.value)


@router.delete("/{run_id}/tags/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_run_tag(
    run_id: str,
    key: str,
    user: User = Depends(current_user),
    __: None = Depends(csrf_protect),
    session: Session = Depends(session_dep),
) -> None:
    runs = RunRepo(session)
    run = runs.get_by_id(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    existing = runs.get_tag(run_id, key)
    if existing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tag not found")
    value = existing.value
    runs.delete_tag(run_id, key)
    AuditRepo(session).record(
        user_id=user.id,
        action="run.tag.delete",
        project_id=run.project_id,
        target_type="run",
        target_id=run_id,
        detail={"key": key, "value": value},
    )
    session.commit()
