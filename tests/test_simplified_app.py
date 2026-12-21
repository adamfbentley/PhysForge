import importlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import torch
from fastapi.testclient import TestClient


@pytest.fixture()
def app_module(tmp_path, monkeypatch):
    module = importlib.import_module("app_simplified.app")

    upload_dir = tmp_path / "uploads"
    results_dir = tmp_path / "results"
    upload_dir.mkdir()
    results_dir.mkdir()

    monkeypatch.setattr(module, "DB_PATH", tmp_path / "physforge.db")
    monkeypatch.setattr(module, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(module, "RESULTS_DIR", results_dir)
    module.processing_status.clear()
    module.live_runs.clear()
    module.init_db()

    yield module

    module.processing_status.clear()
    module.live_runs.clear()


@pytest.fixture()
def client(app_module):
    return TestClient(app_module.app)


def test_health_check_reports_ready_service(client):
    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["service"] == "PhysForge Simplified"
    assert payload["database"] == "ok"
    assert payload["job_count"] == 0
    assert payload["storage"]["uploads"] is True
    assert payload["storage"]["results"] is True


def test_upload_rejects_non_csv_files(client):
    response = client.post(
        "/api/upload",
        files={"file": ("sample.txt", b"x,t,u\n0,0,1\n", "text/plain")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Only CSV files are supported"


def test_upload_creates_job_and_runs_background_processor(client, app_module, monkeypatch):
    def fake_process_job(job_id, filepath):
        result = {
            "equation": "u_t = +0.010000*u_xx",
            "coefficients": {"u_xx": 0.01},
            "r_squared": 0.99,
            "mse": 0.001,
            "final_loss": 0.001,
            "epochs": 1,
            "terms_tested": ["u_xx"],
            "visualization": f"results/{job_id}.png",
            "quality": "excellent",
            "num_terms": 1,
        }
        with sqlite3.connect(app_module.DB_PATH) as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'completed',
                    completed_at = ?,
                    result_data = ?
                WHERE id = ?
                """,
                (datetime.now().isoformat(), json.dumps(result), job_id),
            )
        app_module.processing_status[job_id] = {
            "stage": "complete",
            "progress": "100%",
            "message": "Done",
        }

    monkeypatch.setattr(app_module, "process_job", fake_process_job)

    response = client.post(
        "/api/upload",
        files={"file": ("sample.csv", b"x,t,u\n0,0,1\n", "text/csv")},
    )

    assert response.status_code == 200
    job_id = response.json()["job_id"]
    assert (app_module.UPLOAD_DIR / f"{job_id}.csv").exists()

    job_response = client.get(f"/api/jobs/{job_id}")
    assert job_response.status_code == 200
    job = job_response.json()
    assert job["status"] == "completed"
    assert job["result"]["equation"] == "u_t = +0.010000*u_xx"
    assert job["processing"]["progress"] == "100%"


def test_visualization_endpoint_serves_existing_result_file(client, app_module):
    job_id = "test-job"
    (app_module.RESULTS_DIR / f"{job_id}.png").write_bytes(b"png-bytes")

    response = client.get(f"/api/results/{job_id}/visualization")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == b"png-bytes"


def test_validate_dataset_requires_numeric_finite_columns(app_module):
    valid = pd.DataFrame({"x": [0.0], "t": [0.0], "u": [1.0], "extra": ["ok"]})
    validated = app_module.validate_dataset(valid)

    assert list(validated.columns) == ["x", "t", "u"]

    with pytest.raises(ValueError, match="CSV must contain columns"):
        app_module.validate_dataset(pd.DataFrame({"x": [0.0], "u": [1.0]}))

    with pytest.raises(ValueError, match="only numeric values"):
        app_module.validate_dataset(pd.DataFrame({"x": [0.0], "t": [0.0], "u": ["bad"]}))

    with pytest.raises(ValueError, match="only finite values"):
        app_module.validate_dataset(pd.DataFrame({"x": [0.0], "t": [0.0], "u": [np.inf]}))


def test_process_job_completes_on_gridded_sample_data(app_module, monkeypatch):
    """Run the real pipeline (with a short training run) on a bundled sample."""
    sample = Path(app_module.BASE_DIR) / "sample_heat_equation.csv"
    real_train = app_module.train_pinn_on_data
    monkeypatch.setattr(
        app_module,
        "train_pinn_on_data",
        lambda x, t, u, job_id=None, **_: real_train(x, t, u, epochs=5, job_id=job_id, lbfgs_steps=5),
    )

    job_id = "e2e-job"
    with sqlite3.connect(app_module.DB_PATH) as conn:
        conn.execute(
            "INSERT INTO jobs (id, status, dataset_name, created_at) VALUES (?, 'queued', ?, ?)",
            (job_id, sample.name, datetime.now().isoformat()),
        )

    app_module.process_job(job_id, str(sample))

    with sqlite3.connect(app_module.DB_PATH) as conn:
        status, error, result_data = conn.execute(
            "SELECT status, error, result_data FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()

    assert error is None
    assert status == "completed"
    result = json.loads(result_data)
    assert result["equation"].startswith("u_t =")
    assert isinstance(result["derivative_stable"], bool)
    assert (app_module.RESULTS_DIR / f"{job_id}.png").exists()

    # The training trace (loss history and final weights) is recorded and persisted
    trace = json.loads(app_module.trace_path(job_id).read_text())
    assert trace["losses"] and trace["network_version"] >= 1
    network = trace["network"]
    assert network["sizes"] == [2, 64, 64, 64, 1]
    assert network["parameters"] == 8577
    assert len(network["layers"][0]["W"]) == 64 and len(network["layers"][0]["W"][0]) == 2


def test_discover_equation_identifies_sparse_term(app_module, monkeypatch):
    def fake_compute_derivatives(_model, _x, _t):
        u = torch.zeros(4, 1)
        u_xx = torch.tensor([[1.0], [2.0], [3.0], [4.0]])
        zeros = torch.zeros(4, 1)
        return {
            "u": u,
            "u_x": zeros,
            "u_t": 0.5 * u_xx,
            "u_xx": u_xx,
            "u_tt": zeros,
            "u_xt": zeros,
            "u_xxx": zeros,
        }

    monkeypatch.setattr(app_module, "compute_derivatives", fake_compute_derivatives)

    (
        equation,
        coefficients,
        r_squared,
        terms_tested,
        stability_freq,
        coeff_std,
        derivative_stable,
    ) = app_module.discover_equation(
        model=None,
        x_data=np.arange(4),
        t_data=np.arange(4),
    )

    assert equation == "u_t = +0.500000*u_xx"
    assert coefficients == {"u_xx": pytest.approx(0.5)}
    assert r_squared == pytest.approx(1.0)
    assert "u_xxx" in terms_tested
    assert stability_freq["u_xx"] == pytest.approx(1.0)
    assert coeff_std["u_xx"] == pytest.approx(0.0)
    assert derivative_stable is None


def test_discover_equation_keeps_small_coefficient_on_large_term(app_module, monkeypatch):
    """A term with a small coefficient but a large magnitude (nu * u_xx with
    nu = 0.01) must survive pruning next to an O(1) term."""
    rng = np.random.default_rng(0)
    n = 400
    u = torch.tensor(rng.normal(size=(n, 1)), dtype=torch.float32)
    u_x = torch.tensor(rng.normal(size=(n, 1)), dtype=torch.float32)
    u_xx = torch.tensor(100 * rng.normal(size=(n, 1)), dtype=torch.float32)
    zeros = torch.zeros(n, 1)

    def fake_compute_derivatives(_model, _x, _t):
        return {
            "u": u,
            "u_x": u_x,
            "u_t": 0.01 * u_xx - u * u_x,
            "u_xx": u_xx,
            "u_tt": zeros,
            "u_xt": zeros,
            "u_xxx": zeros,
        }

    monkeypatch.setattr(app_module, "compute_derivatives", fake_compute_derivatives)

    _, coefficients, *_ = app_module.discover_equation(
        model=None, x_data=np.arange(n), t_data=np.zeros(n)
    )

    assert set(coefficients) == {"u_xx", "u*u_x"}
    assert coefficients["u_xx"] == pytest.approx(0.01, rel=1e-4)
    assert coefficients["u*u_x"] == pytest.approx(-1.0, rel=1e-4)


def test_pinn_normalization_preserves_derivative_units(app_module):
    """Derivatives of the normalised surrogate must be in the raw data units."""
    model = app_module.PINN()
    model.set_normalization(np.array([0.0, 10.0]), np.array([0.0, 4.0]), np.array([-3.0, 5.0]))
    x = torch.tensor([[2.5]], requires_grad=True)
    t = torch.tensor([[1.0]], requires_grad=True)

    u = model(x, t)
    (u_x,) = torch.autograd.grad(u, x)

    eps = 1e-3
    with torch.no_grad():
        fd = (model(x + eps, t) - model(x - eps, t)) / (2 * eps)
    assert u_x.item() == pytest.approx(fd.item(), rel=1e-2, abs=1e-4)


def test_discover_equation_rejects_collinear_spurious_pair(app_module, monkeypatch):
    """Noise along a direction nearly spanned by u and u**2 (u in [0.8, 1])
    gives them large opposite-sign coefficients that survive a fixed
    threshold; cross-validated selection must reject them."""
    rng = np.random.default_rng(0)
    n = 1000
    u = rng.uniform(0.8, 1.0, n)
    u_xx = 100 * rng.normal(size=n)
    u_x = rng.normal(size=n)
    u_t = 0.01 * u_xx + 2 * (1 - u) ** 2 + 0.05 * rng.normal(size=n)

    def column(values):
        return torch.tensor(values, dtype=torch.float32).reshape(-1, 1)

    def fake_compute_derivatives(_model, _x, _t):
        return {
            "u": column(u),
            "u_x": column(u_x),
            "u_t": column(u_t),
            "u_xx": column(u_xx),
            "u_tt": column(np.zeros(n)),
            "u_xt": column(np.zeros(n)),
            "u_xxx": column(rng.normal(size=n)),
        }

    monkeypatch.setattr(app_module, "compute_derivatives", fake_compute_derivatives)
    x, t = np.arange(n, dtype=float), np.zeros(n)

    _, fixed, *_ = app_module.discover_equation(model=None, x_data=x, t_data=t, threshold=0.05)
    assert {"u", "u²"} <= set(fixed)  # the failure mode this guards against

    _, coefficients, *_ = app_module.discover_equation(model=None, x_data=x, t_data=t)
    assert set(coefficients) == {"u_xx"}
    assert coefficients["u_xx"] == pytest.approx(0.01, rel=0.01)


def test_network_snapshot_reproduces_model_output(app_module):
    """The browser evaluates the network from the snapshot, so a plain numpy
    forward pass over it must match the torch model."""
    torch.manual_seed(0)
    model = app_module.PINN()
    model.set_normalization(np.array([0.0, 2.0]), np.array([0.0, 1.0]), np.array([-1.0, 3.0]))
    snap = json.loads(json.dumps(app_module.network_snapshot(model, digits=8)))

    x, t = np.array([0.3, 1.7]), np.array([0.2, 0.9])
    h = (np.stack([x, t], axis=1) - snap["in_center"]) / snap["in_half_range"]
    for i, layer in enumerate(snap["layers"]):
        h = h @ np.array(layer["W"]).T + np.array(layer["b"])
        if i < len(snap["layers"]) - 1:
            h = np.tanh(h)
    u = h[:, 0] * snap["out_std"] + snap["out_mean"]

    np.testing.assert_allclose(u, app_module.predict(model, x, t), rtol=1e-4, atol=1e-5)


def test_live_endpoint_sends_weights_only_when_newer(client, app_module):
    model = app_module.PINN()
    app_module.record_trace("live-job", [[0, 1.0, 1.1, "adam"]], model, phase="adam")
    app_module.processing_status["live-job"] = {"stage": "training", "progress": "0/5", "message": "go"}

    first = client.get("/api/jobs/live-job/live").json()
    assert first["stage"] == "training"
    assert first["losses"] == [[0, 1.0, 1.1, "adam"]]
    assert first["network_version"] == 1
    assert first["network"]["sizes"] == [2, 64, 64, 64, 1]

    again = client.get("/api/jobs/live-job/live?network_version=1").json()
    assert again["network"] is None

    assert client.get("/api/jobs/unknown/live").status_code == 404


def test_sample_run_creates_job(client, app_module, monkeypatch):
    calls = []
    monkeypatch.setattr(app_module, "process_job", lambda job_id, filepath: calls.append(filepath))

    samples = client.get("/api/samples").json()
    assert {s["id"] for s in samples} == {"heat", "burgers", "kdv"}

    response = client.post("/api/samples/heat/run")
    assert response.status_code == 200
    job_id = response.json()["job_id"]
    assert calls and (app_module.UPLOAD_DIR / f"{job_id}.csv").exists()
    assert client.get(f"/api/jobs/{job_id}").json()["dataset_name"] == "sample_heat_equation.csv"

    assert client.post("/api/samples/nope/run").status_code == 404


def test_data_endpoint_thins_gridded_data(client, app_module):
    xs, ts = np.linspace(0, 1, 50), np.linspace(0, 2, 40)
    X, T = np.meshgrid(xs, ts)
    df = pd.DataFrame({"x": X.ravel(), "t": T.ravel(), "u": (X + 10 * T).ravel()})
    df.to_csv(app_module.UPLOAD_DIR / "grid-job.csv", index=False)

    data = client.get("/api/jobs/grid-job/data?max_points=20").json()
    assert data["grid"] is True and data["n_points"] == 2000
    assert len(data["x"]) == 20 and len(data["t"]) == 20
    assert data["u"][-1][0] == pytest.approx(data["x"][0] + 10 * data["t"][-1])

    assert client.get("/api/jobs/missing/data").status_code == 404


def test_data_endpoint_sends_uneven_grid_as_points(client, app_module):
    xs, ts = np.array([0.0, 0.1, 0.5, 1.0]), np.linspace(0, 1, 5)
    X, T = np.meshgrid(xs, ts)
    pd.DataFrame({"x": X.ravel(), "t": T.ravel(), "u": X.ravel()}).to_csv(
        app_module.UPLOAD_DIR / "uneven-job.csv", index=False
    )

    data = client.get("/api/jobs/uneven-job/data").json()
    assert data["grid"] is False
    assert len(data["x"]) == 20
