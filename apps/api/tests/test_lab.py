import pytest
from fastapi.testclient import TestClient

from portev.api import lab
from portev.batch_eval import comparison


def test_comparison_contract(monkeypatch):
    with TestClient(lab.app) as client:
        assert client.get("/lab/health").json() == {"version": "1.0"}
        assert client.post("/lab/compare").status_code == 405
        assert client.get("/api/v1/runs").status_code == 404
        for query in [
            "at=0",
            "at=451",
            "kind=4",
            "seed=-1",
            "count=13",
            "charger=4",
            "mode=bad",
            "kind=-1&mode=branch",
        ]:
            assert client.get("/lab/compare?" + query).status_code == 422
        assert client.get("/lab/compare?sid=S032").status_code == 404
        result = client.get("/lab/compare?mode=branch")
        assert result.status_code == 200
        data = result.json()
        assert data["version"] == "1.0" and data["window_min"] == 20
        assert data["left"]["initial"] == "rolling_heuristic"
        assert data["left"]["method"] == "fcfs_baseline"
        assert data["event"]["event_id"] == "S006-LIVE"
        for error, status in [
            (comparison.PrefixConflict, 409),
            (FileNotFoundError, 503),
            (TimeoutError, 504),
        ]:

            def fail(*args, exc=error, **kwargs):
                raise exc

            monkeypatch.setattr(comparison, "compare", fail)
            assert client.get("/lab/compare").status_code == status


def test_conflict_in_the_same_minute():
    event = {"k": "disturbance.applied", "t": 117, "seq": 2}
    before = {"k": "task.assigned", "t": 117, "seq": 1}
    side = {"events": [before, event], "decisions": []}
    with pytest.raises(comparison.PrefixConflict):
        comparison.check_prefix(side, {**side, "events": [{**before, "id": "other"}, event]})
    with pytest.raises(TimeoutError):
        comparison.compare(cancelled=lambda: True)


def test_lab_rejects_excess_work_and_releases_capacity(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    entered = threading.Barrier(3, timeout=10)
    release = threading.Event()

    def occupied(*args, **kwargs):
        entered.wait()
        assert release.wait(10)
        return {"version": "1.0"}

    monkeypatch.setattr(comparison, "compare", occupied)
    with TestClient(lab.app) as client, ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(client.get, "/lab/compare") for _ in range(2)]
        try:
            entered.wait()
            assert client.get("/lab/compare").status_code == 429
            assert client.get("/lab/health").status_code == 200
        finally:
            release.set()
        assert all(f.result().status_code == 200 for f in futures)


def test_lab_repeated_results_and_cancellation():
    for mode in ("dual", "branch"):
        one = comparison.compare(mode=mode)
        two = comparison.compare(mode=mode)
        for key in ("left", "right"):
            assert one[key].pop("timings") and two[key].pop("timings")
        assert one == two
    with pytest.raises(ValueError, match="disturbance"):
        comparison.compare(mode="branch", kind=-1)
