"""Commit (git sha) as a first-class, searchable run field.

CI tags every run with a unique ``sha``; showing those as filter chips buries the
useful tags. Instead the runs list exposes a ``commit`` and a server-side ``q``
search, run detail lists its failed cases, and global search finds runs by sha.
"""

import pytest

from prism_api.models.project import Project
from prism_api.models.run import RunStatus, TestRun
from prism_api.models.suite import CaseStatus, TestCase, TestSuite
from prism_api.repos.runs import RunRepo
from prism_api.services.run_commit import run_commit

SHA_A = "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b"
SHA_B = "1111111111222222222233333333334444444444"


# --- run_commit -------------------------------------------------------------


def test_run_commit_prefers_ci_sha_and_url() -> None:
    ci = {"sha": SHA_A, "commit_url": f"https://github.com/o/r/commit/{SHA_A}"}
    assert run_commit(ci, {"sha": SHA_B}) == (SHA_A, ci["commit_url"])


def test_run_commit_falls_back_to_commit_tags() -> None:
    assert run_commit(None, {"branch": "main", "sha": SHA_B}) == (SHA_B, None)
    assert run_commit({}, {"GIT_COMMIT": SHA_B}) == (SHA_B, None)
    assert run_commit(None, {"branch": "main"}) == (None, None)


def test_run_commit_builds_github_url_from_repository() -> None:
    ci = {"provider": "github", "repository": "o/r", "sha": SHA_A}
    assert run_commit(ci, {}) == (SHA_A, f"https://github.com/o/r/commit/{SHA_A}")


# --- fixtures ---------------------------------------------------------------


def _login(client) -> str:
    client.post("/api/v1/auth/login", json={"email": "admin@x.com", "password": "pw"})
    return client.cookies.get("prism_csrf") or ""


@pytest.fixture
def runs(db_session, seed_admin):  # type: ignore[no-untyped-def]
    p = Project(slug="proj", name="Proj")
    db_session.add(p)
    db_session.flush()
    repo = RunRepo(db_session)
    a = TestRun(project_id=p.id, name="nightly-1", status=RunStatus.FAIL, ci={"sha": SHA_A})
    b = TestRun(project_id=p.id, name="nightly-2", status=RunStatus.PASS)
    c = TestRun(project_id=p.id, name="pr-7", status=RunStatus.PASS)
    db_session.add_all([a, b, c])
    db_session.flush()
    repo.add_tag(b.id, "sha", SHA_B)
    repo.add_tag(b.id, "branch", "main")
    repo.add_tag(c.id, "branch", "feature/x")
    db_session.commit()
    return {"a": a.id, "b": b.id, "c": c.id}


# --- runs list --------------------------------------------------------------


def _ids(resp) -> set[str]:  # type: ignore[no-untyped-def]
    assert resp.status_code == 200, resp.text
    return {r["id"] for r in resp.json()}


def test_runs_list_exposes_commit(client, runs) -> None:
    _login(client)
    body = client.get("/api/v1/runs", params={"project": "proj"}).json()
    commits = {r["id"]: r["commit"] for r in body}
    assert commits == {runs["a"]: SHA_A, runs["b"]: SHA_B, runs["c"]: None}


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("9a8b7c", {"a"}),  # CI sha prefix
        ("9A8B7C", {"a"}),  # case-insensitive
        ("1111111111", {"b"}),  # sha tag prefix
        ("feature", {"c"}),  # any tag value
        ("nightly", {"a", "b"}),  # run name
        ("nope", set()),
    ],
)
def test_runs_list_q_search(client, runs, q, expected) -> None:
    _login(client)
    got = _ids(client.get("/api/v1/runs", params={"project": "proj", "q": q}))
    assert got == {runs[k] for k in expected}


def test_runs_list_q_combines_with_status(client, runs) -> None:
    _login(client)
    got = _ids(
        client.get("/api/v1/runs", params={"project": "proj", "q": "nightly", "status": "pass"})
    )
    assert got == {runs["b"]}


# --- run detail failures ----------------------------------------------------


def test_run_detail_lists_failed_cases(client, runs, db_session, storage_fixture) -> None:
    _login(client)
    suite = TestSuite(run_id=runs["a"], name="hw", pass_count=1, fail_count=2)
    db_session.add(suite)
    db_session.flush()
    db_session.add_all(
        [
            TestCase(suite_id=suite.id, classname="t", name="ok", status=CaseStatus.PASS),
            TestCase(
                suite_id=suite.id,
                classname="t",
                name="rx_gain",
                status=CaseStatus.FAIL,
                failure_message="AssertionError: gain 3.1 dB below spec\nmore detail",
            ),
            TestCase(suite_id=suite.id, classname="t", name="boot", status=CaseStatus.ERROR),
        ]
    )
    db_session.commit()
    body = client.get(f"/api/v1/runs/{runs['a']}").json()
    failures = body["failures"]
    assert [(f["name"], f["status"]) for f in failures] == [("boot", "error"), ("rx_gain", "fail")]
    assert failures[1]["suite_name"] == "hw"
    assert failures[1]["failure_message"].startswith("AssertionError: gain 3.1 dB")
    assert body["commit"] == SHA_A


def test_run_detail_no_failures(client, runs, storage_fixture) -> None:
    _login(client)
    assert client.get(f"/api/v1/runs/{runs['c']}").json()["failures"] == []


# --- global search ----------------------------------------------------------


def test_global_search_finds_runs_by_sha(client, runs) -> None:
    _login(client)
    hits = client.get("/api/v1/search", params={"q": "9a8b7c6"}).json()
    run_hits = [h for h in hits if h["kind"] == "run"]
    assert [h["run_id"] for h in run_hits] == [runs["a"]]
    assert "9a8b7c6d5e4f" in run_hits[0]["subtitle"]

    hits = client.get("/api/v1/search", params={"q": "11111111112"}).json()
    assert [h["run_id"] for h in hits if h["kind"] == "run"] == [runs["b"]]
