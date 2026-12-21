"""
PhysForge - Simplified Full Stack Application

A working end-to-end application for:
1. Uploading datasets (CSV)
2. Training Physics-Informed Neural Networks
3. Discovering governing equations

Single-service architecture using FastAPI + SQLite
"""

from fastapi import FastAPI, File, UploadFile, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import numpy as np
import torch
import torch.nn as nn
import pandas as pd
import matplotlib
matplotlib.use('Agg')  # Non-interactive backend
import matplotlib.pyplot as plt
import sqlite3
import json
import os
from datetime import datetime
from pathlib import Path
import uuid
import copy

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
RESULTS_DIR = BASE_DIR / "results"
STATIC_DIR = BASE_DIR / "static"

# Create necessary directories
for directory in (UPLOAD_DIR, RESULTS_DIR, STATIC_DIR):
    directory.mkdir(exist_ok=True)

# Number of Adam steps used to fit the surrogate for each job
TRAINING_EPOCHS = 5000
# L-BFGS iterations run after Adam to tighten the fit
LBFGS_STEPS = 1000
# Term selection: a candidate term set is accepted if its cross-validated
# relative residual is within this of the best (see select_support)
CV_TOLERANCE = 0.02
# Fraction of the x and t ranges excluded at each edge before regression
EDGE_TRIM = 0.05

# Global status tracker for real-time progress
processing_status = {}

# Live training trace per job, read by the UI while a job runs:
#   {"losses": [[step, train_loss, val_loss or None, phase], ...],
#    "network": weight snapshot (see network_snapshot), "network_version": int}
# Completed jobs persist the final trace to RESULTS_DIR/<job_id>_trace.json.
live_runs = {}
# Record a loss point every LOSS_EVERY Adam epochs, and a weight snapshot
# every SNAPSHOT_EVERY epochs (and after every L-BFGS chunk)
LOSS_EVERY = 25
SNAPSHOT_EVERY = 100

# Sample datasets bundled with the app, offered as one-click demo runs
SAMPLE_DATASETS = {
    "heat": {
        "file": "sample_heat_equation.csv",
        "title": "Heat",
        "equation": "u_t = 0.01*u_xx",
    },
    "burgers": {
        "file": "sample_burgers_equation.csv",
        "title": "Burgers",
        "equation": "u_t = 0.1*u_xx - u*u_x",
    },
    "kdv": {
        "file": "sample_kdv_equation.csv",
        "title": "KdV",
        "equation": "u_t = -6*u*u_x - u_xxx",
    },
}

app = FastAPI(title="PhysForge", version="1.0.0")

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Database setup
DB_PATH = BASE_DIR / "physforge.db"

def init_db():
    """Initialize SQLite database"""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            status TEXT,
            dataset_name TEXT,
            created_at TEXT,
            completed_at TEXT,
            error TEXT,
            result_data TEXT
        )
    ''')
    conn.commit()
    conn.close()

init_db()

def validate_dataset(df: pd.DataFrame):
    """Validate uploaded CSV data before starting expensive training."""
    required_columns = ["x", "t", "u"]
    missing_columns = [col for col in required_columns if col not in df.columns]
    if missing_columns:
        raise ValueError("CSV must contain columns: x, t, u")

    if df.empty:
        raise ValueError("CSV must contain at least one data row")

    numeric_data = df[required_columns].apply(pd.to_numeric, errors="coerce")
    if numeric_data.isnull().any().any():
        raise ValueError("Columns x, t, and u must contain only numeric values")

    if not np.isfinite(numeric_data.to_numpy()).all():
        raise ValueError("Columns x, t, and u must contain only finite values")

    return numeric_data

# PINN Model
class PINN(nn.Module):
    """Neural surrogate u(x, t) with built-in input/output scaling.

    Inputs are mapped affinely to [-1, 1] and the output is de-standardised
    inside forward(), so autograd derivatives with respect to the raw x and t
    are in the data's own units with no extra bookkeeping.
    """

    def __init__(self, layers=(2, 64, 64, 64, 1)):
        super().__init__()
        self.layers = nn.ModuleList(
            nn.Linear(layers[i], layers[i + 1]) for i in range(len(layers) - 1)
        )
        self.register_buffer("in_center", torch.zeros(2))
        self.register_buffer("in_half_range", torch.ones(2))
        self.register_buffer("out_mean", torch.zeros(1))
        self.register_buffer("out_std", torch.ones(1))

    def set_normalization(self, x, t, u):
        """Fit the input/output scaling to training data (1D numpy arrays)."""
        inputs = np.stack([np.asarray(x), np.asarray(t)], axis=1)
        lo, hi = inputs.min(axis=0), inputs.max(axis=0)
        half_range = np.where(hi > lo, (hi - lo) / 2, 1.0)
        u = np.asarray(u)
        u_std = u.std() if u.std() > 0 else 1.0
        self.in_center.copy_(torch.tensor((hi + lo) / 2, dtype=torch.float32))
        self.in_half_range.copy_(torch.tensor(half_range, dtype=torch.float32))
        self.out_mean.fill_(float(u.mean()))
        self.out_std.fill_(float(u_std))

    def forward(self, x, t):
        h = (torch.cat([x, t], dim=1) - self.in_center) / self.in_half_range
        for layer in self.layers[:-1]:
            h = torch.tanh(layer(h))
        return self.layers[-1](h) * self.out_std + self.out_mean

def network_snapshot(model, digits=4):
    """Framework-neutral description of a trained MLP surrogate, for the UI.

    The browser re-evaluates the network from this (forward pass and
    derivatives), so the visualisation does not depend on PyTorch: any
    backend that produces the same structure can drive it.
    Weights are rounded to ``digits`` significant figures to keep it small.
    """
    def rounded(tensor):
        values = tensor.detach().cpu().numpy().astype(float)
        return np.vectorize(lambda v: float(f"{v:.{digits}g}"))(values).tolist() if values.size else []

    linear_layers = list(model.layers)
    return {
        "activation": "tanh",
        "sizes": [linear_layers[0].in_features] + [layer.out_features for layer in linear_layers],
        "inputs": ["x", "t"],
        "output": "u",
        "parameters": int(sum(p.numel() for p in model.parameters())),
        "layers": [{"W": rounded(layer.weight), "b": rounded(layer.bias)} for layer in linear_layers],
        "in_center": model.in_center.tolist(),
        "in_half_range": model.in_half_range.tolist(),
        "out_mean": float(model.out_mean.item()),
        "out_std": float(model.out_std.item()),
    }


def record_trace(job_id, losses=None, model=None, phase=None):
    """Append loss points and/or a weight snapshot to a job's live trace."""
    if not job_id:
        return
    run = live_runs.setdefault(job_id, {"losses": [], "network": None, "network_version": 0, "phase": None})
    if phase:
        run["phase"] = phase
    if losses:
        run["losses"].extend(losses)
    if model is not None:
        run["network"] = network_snapshot(model)
        run["network_version"] += 1


def trace_path(job_id):
    return RESULTS_DIR / f"{job_id}_trace.json"


def load_trace(job_id):
    """Live trace if the job is in memory, else the persisted one, else None."""
    if job_id in live_runs:
        return live_runs[job_id]
    path = trace_path(job_id)
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return None
    return None


def predict(model, x_data, t_data):
    """Evaluate a trained surrogate at the given points; returns a 1D array."""
    x_tensor = torch.tensor(np.asarray(x_data), dtype=torch.float32).reshape(-1, 1)
    t_tensor = torch.tensor(np.asarray(t_data), dtype=torch.float32).reshape(-1, 1)
    with torch.no_grad():
        return model(x_tensor, t_tensor).numpy().flatten()

def compute_derivatives(model, x, t):
    """Compute derivatives using automatic differentiation
    
    Returns comprehensive set of derivatives for equation discovery:
    - First derivatives: u_x, u_t
    - Second derivatives: u_xx, u_tt, u_xt
    - Third derivatives: u_xxx
    """
    x.requires_grad_(True)
    t.requires_grad_(True)
    
    u = model(x, t)
    
    # First derivatives
    u_t = torch.autograd.grad(u, t, torch.ones_like(u), create_graph=True, retain_graph=True)[0]
    u_x = torch.autograd.grad(u, x, torch.ones_like(u), create_graph=True, retain_graph=True)[0]
    
    # Second derivatives
    u_xx = torch.autograd.grad(u_x, x, torch.ones_like(u_x), create_graph=True, retain_graph=True)[0]
    u_tt = torch.autograd.grad(u_t, t, torch.ones_like(u_t), create_graph=True, retain_graph=True)[0]
    u_xt = torch.autograd.grad(u_x, t, torch.ones_like(u_x), create_graph=True, retain_graph=True)[0]
    
    # Third derivative (for KdV, etc.)
    u_xxx = torch.autograd.grad(u_xx, x, torch.ones_like(u_xx), create_graph=True, retain_graph=True)[0]
    
    return {
        'u': u,
        'u_x': u_x,
        'u_t': u_t,
        'u_xx': u_xx,
        'u_tt': u_tt,
        'u_xt': u_xt,
        'u_xxx': u_xxx
    }

def train_pinn_on_data(x_data, t_data, u_data, epochs=TRAINING_EPOCHS, job_id=None, seed=0,
                       lbfgs_steps=LBFGS_STEPS, val_fraction=0.1):
    """Fit the neural surrogate u(x, t) to the data.

    The loss is the data misfit only. No derivative penalty is applied: the
    derivatives of the surrogate are the regression inputs for discovery, and
    penalising them (e.g. mean(u_t**2)) biases the recovered coefficients
    towards zero. Inputs/outputs are normalised inside the model, and the
    learning rate decays by 100x over the Adam stage, followed by L-BFGS.

    A random ``val_fraction`` of the points is held out, and the weights with
    the lowest validation loss across both stages are kept. On clean data the
    validation loss keeps falling and training runs to completion; on noisy
    data this stops the surrogate from fitting the noise, whose high-frequency
    wiggles would otherwise corrupt u_xx and u_xxx.
    """
    if seed is not None:
        torch.manual_seed(seed)
    model = PINN()
    model.set_normalization(x_data, t_data, u_data)
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
    scheduler = torch.optim.lr_scheduler.ExponentialLR(optimizer, gamma=0.01 ** (1 / max(1, epochs)))

    def as_column(values):
        return torch.tensor(np.asarray(values), dtype=torch.float32).reshape(-1, 1)

    n_points = len(x_data)
    rng = np.random.default_rng(seed)
    val_mask = rng.random(n_points) < val_fraction
    if val_mask.sum() < 10 or (~val_mask).sum() < 10:
        val_mask = np.zeros(n_points, dtype=bool)  # too few points to hold any out
    train_mask = ~val_mask

    x_tensor, t_tensor, u_tensor = (
        as_column(np.asarray(a)[train_mask]) for a in (x_data, t_data, u_data)
    )
    x_val, t_val, u_val = (as_column(np.asarray(a)[val_mask]) for a in (x_data, t_data, u_data))
    # Measure losses in standardised units so they are comparable across datasets
    u_scale = model.out_std.item()

    def data_loss(x, t, u):
        return torch.mean(((model(x, t) - u) / u_scale) ** 2)

    best = {"loss": float("inf"), "state": None}

    def checkpoint():
        """Record the weights if validation loss improved; return True if it did."""
        if not val_mask.any():
            return True
        with torch.no_grad():
            val_loss = data_loss(x_val, t_val, u_val).item()
        if val_loss < best["loss"]:
            best["loss"] = val_loss
            best["state"] = copy.deepcopy(model.state_dict())
            return True
        return False

    losses = []

    print(f"Starting PINN training: {epochs} epochs, {n_points} data points "
          f"({int(val_mask.sum())} held out for validation)", flush=True)
    if job_id:
        processing_status[job_id] = {
            "stage": "training",
            "progress": f"0/{epochs}",
            "message": f"🚀 Starting PINN training with {n_points} data points..."
        }

    for epoch in range(epochs):
        optimizer.zero_grad()
        loss = data_loss(x_tensor, t_tensor, u_tensor)
        loss.backward()
        optimizer.step()
        scheduler.step()

        losses.append(loss.item())
        if epoch % 50 == 0 or epoch == epochs - 1:
            checkpoint()

        if job_id and (epoch % LOSS_EVERY == 0 or epoch == epochs - 1):
            val = None
            if val_mask.any():
                with torch.no_grad():
                    val = data_loss(x_val, t_val, u_val).item()
            snapshot_now = epoch % SNAPSHOT_EVERY == 0 or epoch == epochs - 1
            record_trace(job_id, [[epoch, losses[-1], val, "adam"]],
                         model if snapshot_now else None, phase="adam")

        if epoch % 1000 == 0:
            print(f"  Epoch {epoch}/{epochs}, Loss: {loss.item():.6f}", flush=True)

        # Update progress for the UI
        if job_id and (epoch % 20 == 0 or epoch == 1):
            percent = (epoch / epochs) * 100
            processing_status[job_id] = {
                "stage": "training",
                "progress": f"{epoch}/{epochs}",
                "message": f"⚡ Epoch {epoch}/{epochs} ({percent:.1f}%) - Loss: {loss.item():.6f}"
            }

    if best["state"] is not None:
        model.load_state_dict(best["state"])

    # Second-order polish: L-BFGS reaches a much tighter fit than Adam alone,
    # which matters because discovery uses second and third derivatives. It
    # runs in chunks so that validation can stop it once it starts fitting noise.
    if lbfgs_steps > 0:
        if job_id:
            processing_status[job_id] = {
                "stage": "training",
                "progress": f"{epochs}/{epochs}",
                "message": f"🔧 Refining fit with L-BFGS (up to {lbfgs_steps} iterations)...",
            }
        chunk = min(50, lbfgs_steps)
        lbfgs = torch.optim.LBFGS(
            model.parameters(), lr=1.0, max_iter=chunk,
            tolerance_grad=1e-12, tolerance_change=1e-15, history_size=50,
            line_search_fn="strong_wolfe",
        )

        def closure():
            lbfgs.zero_grad()
            closure_loss = data_loss(x_tensor, t_tensor, u_tensor)
            closure_loss.backward()
            return closure_loss

        stale_chunks = 0
        for chunk_index in range(max(1, lbfgs_steps // chunk)):
            lbfgs.step(closure)
            with torch.no_grad():
                losses.append(data_loss(x_tensor, t_tensor, u_tensor).item())
            if not np.isfinite(losses[-1]):
                break
            if job_id:
                val = None
                if val_mask.any():
                    with torch.no_grad():
                        val = data_loss(x_val, t_val, u_val).item()
                record_trace(job_id, [[epochs + (chunk_index + 1) * chunk, losses[-1], val, "lbfgs"]],
                             model, phase="lbfgs")
            stale_chunks = 0 if checkpoint() else stale_chunks + 1
            if stale_chunks >= 3:
                break

        if best["state"] is not None:
            model.load_state_dict(best["state"])
            with torch.no_grad():
                losses.append(data_loss(x_tensor, t_tensor, u_tensor).item())

    model.validation_loss = best["loss"] if val_mask.any() else None
    # The kept (best-validation) weights are what discovery differentiates
    record_trace(job_id, model=model, phase="done")

    print(f"Training complete. Final loss: {losses[-1]:.6f}", flush=True)
    if job_id:
        processing_status[job_id] = {
            "stage": "training_complete",
            "progress": f"{epochs}/{epochs}",
            "message": f"✅ Training complete! Final loss: {losses[-1]:.6f}"
        }
    
    return model, losses

def stlsq(X, y, threshold):
    """Sequentially thresholded least squares with normalised thresholding.

    Each column is scaled to unit RMS, so a normalised coefficient measures
    that term's contribution to u_t. Terms whose normalised coefficient is
    below ``threshold`` times the largest are pruned and the rest refitted,
    until the active set stops changing. Raw coefficients depend on units
    (nu = 0.01 can multiply a u_xx that is O(100)), so thresholding them
    would prune small-but-real terms. Returns coefficients in physical units.
    """
    X_scale = np.sqrt(np.mean(X**2, axis=0))
    X_scale[X_scale < 1e-10] = 1.0
    X_norm = X / X_scale
    active = np.ones(X_norm.shape[1], dtype=bool)
    coeffs_norm = np.zeros(X_norm.shape[1])
    for _ in range(X_norm.shape[1] + 1):
        coeffs_norm = np.zeros(X_norm.shape[1])
        coeffs_norm[active], *_ = np.linalg.lstsq(X_norm[:, active], y, rcond=None)
        max_c = np.max(np.abs(coeffs_norm))
        if max_c == 0:
            break
        new_active = np.abs(coeffs_norm) >= threshold * max_c
        if np.array_equal(new_active, active):
            break
        active = new_active
    return coeffs_norm / X_scale


def cv_relative_residual(X, y, support, folds):
    """K-fold cross-validated residual of a least-squares fit on ``support``,
    relative to the norm of y (0 = perfect prediction of held-out u_t)."""
    y_norm_sq = float(np.sum(y**2))
    if y_norm_sq == 0 or not support.any():
        return 1.0
    squared_error = 0.0
    for k in np.unique(folds):
        train, test = folds != k, folds == k
        coeffs, *_ = np.linalg.lstsq(X[train][:, support], y[train], rcond=None)
        squared_error += float(np.sum((y[test] - X[test][:, support] @ coeffs) ** 2))
    return float(np.sqrt(squared_error / y_norm_sq))


def select_support(X, y, rng, tolerance=CV_TOLERANCE, n_folds=5,
                   thresholds=np.geomspace(0.005, 0.9, 40)):
    """Choose which library terms are active, by cross-validation.

    STLSQ is run over a range of thresholds, giving a set of candidate term
    sets from dense to sparse. Each is scored by its K-fold cross-validated
    residual, and the sparsest set whose residual is within ``tolerance``
    (absolute, in relative-residual units) of the best is chosen.

    A single fixed threshold fails on noisy data: noise in the surrogate's
    derivatives lets nearly collinear terms (e.g. u and u**2 when u is in
    [0, 1]) take large opposite-sign coefficients that barely improve the fit
    but stay above any fixed relative threshold.

    Returns (support mask, threshold that produces it, CV residual).
    """
    folds = rng.integers(0, n_folds, len(y))
    candidates = {}
    for thr in thresholds:
        support = stlsq(X, y, thr) != 0
        candidates.setdefault(tuple(support), []).append(thr)

    scored = []
    for key, thrs in candidates.items():
        support = np.array(key)
        if support.any():
            scored.append((cv_relative_residual(X, y, support, folds), int(support.sum()), support, thrs))
    best_residual = min(item[0] for item in scored)
    eligible = [item for item in scored if item[0] <= best_residual + tolerance]
    residual, _, support, thrs = min(eligible, key=lambda item: (item[1], item[0]))
    # Representative threshold for this support (used for bootstrap resamples)
    chosen_threshold = float(np.sqrt(min(thrs) * max(thrs)))
    return support, chosen_threshold, residual


def interior_mask(x_data, t_data, edge_fraction=EDGE_TRIM):
    """Points away from the edges of the sampled x and t ranges.

    Surrogate derivatives are least reliable near the domain boundary, where
    the network is constrained from one side only.
    """
    keep = np.ones(len(x_data), dtype=bool)
    for values in (np.asarray(x_data), np.asarray(t_data)):
        lo, hi = values.min(), values.max()
        if hi > lo:
            margin = edge_fraction * (hi - lo)
            keep &= (values > lo + margin) & (values < hi - margin)
    return keep

def discover_equation(model, x_data, t_data, threshold: Optional[float] = None, job_id: Optional[str] = None,
                      bootstrap_samples: int = 10, sample_ratio: float = 0.7,
                      seed: Optional[int] = 0) -> tuple:
    """
    Discover the PDE behind a trained surrogate by sparse regression of u_t on a
    library of candidate terms, with bootstrap stability analysis.

    Points within EDGE_TRIM of the edges of the x and t ranges are excluded,
    because surrogate derivatives are least reliable there. The active terms
    are chosen by cross-validation over a range of STLSQ thresholds (see
    select_support), unless a fixed ``threshold`` is given.

    Args:
        model: Trained PINN model.
        x_data, t_data: Arrays of space/time coordinates (1D).
        threshold: Optional fixed STLSQ threshold, relative to the largest coefficient
                   after each library column is scaled to unit RMS. None (default)
                   chooses the terms by cross-validation instead.
        job_id: Optional job identifier for UI progress updates.
        bootstrap_samples: Number of bootstrap runs for stability estimation.
        sample_ratio: Fraction of data points used in each bootstrap resample.
        seed: Seed for the resampling RNG (None for non-deterministic).

    Returns:
        equation_str: Human-readable PDE (e.g., "u_t = 0.010*u_xx - 0.100*u*u_x").
        coefficients: Dictionary of active terms and their coefficients.
        r_squared: Goodness of fit on the points used for regression.
        term_names: List of all candidate terms considered.
        stability_freq: Dict mapping term name to selection frequency across bootstraps (0-1).
        coeff_std: Dict mapping term name to standard deviation of coefficients across bootstraps.
        derivative_stable: Optional boolean indicating whether autograd derivatives agree with
                          finite-difference approximations (True => derivatives reliable).
    """
    print(f"Starting equation discovery using all {len(x_data)} data points", flush=True)
    if job_id:
        processing_status[job_id] = {
            "stage": "discovery",
            "progress": "0%",
            "message": f"🔬 Computing derivatives on {len(x_data)} data points..."
        }

    # Convert inputs to tensors for autograd
    x_tensor = torch.tensor(x_data, dtype=torch.float32).reshape(-1, 1)
    t_tensor = torch.tensor(t_data, dtype=torch.float32).reshape(-1, 1)

    # Compute derivatives via autograd
    derivs = compute_derivatives(model, x_tensor, t_tensor)

    # Flatten target and u for convenience
    u_t_np = derivs['u_t'].detach().numpy().flatten()
    u_np = derivs['u'].detach().numpy().flatten()

    # ------------------------------------------------------------------
    # Finite difference derivative sanity check on a regular grid
    derivative_stable = None
    try:
        # Check if the dataset forms a complete grid (n_x * n_t)
        xs = np.unique(x_data)
        ts = np.unique(t_data)
        if len(xs) * len(ts) == len(u_np):
            # Reshape predictions into grid
            with torch.no_grad():
                u_pred = model(x_tensor, t_tensor).numpy().flatten()
            u_pred_grid = u_pred.reshape(len(ts), len(xs))
            # Finite difference along x and t (interior points)
            dx = xs[1] - xs[0] if len(xs) > 1 else 1.0
            dt = ts[1] - ts[0] if len(ts) > 1 else 1.0
            # Compute FD derivatives on grid (central difference)
            fd_u_x = (u_pred_grid[:, 2:] - u_pred_grid[:, :-2]) / (2 * dx)
            fd_u_t = (u_pred_grid[2:, :] - u_pred_grid[:-2, :]) / (2 * dt)
            # Autograd derivatives on matching interior points
            u_x_autograd = derivs['u_x'].detach().numpy().flatten().reshape(len(ts), len(xs))
            u_t_autograd = derivs['u_t'].detach().numpy().flatten().reshape(len(ts), len(xs))
            u_x_autograd_int = u_x_autograd[:, 1:-1]
            u_t_autograd_int = u_t_autograd[1:-1, :]
            # Compute relative errors
            err_x = np.linalg.norm(fd_u_x - u_x_autograd_int) / (np.linalg.norm(u_x_autograd_int) + 1e-12)
            err_t = np.linalg.norm(fd_u_t - u_t_autograd_int) / (np.linalg.norm(u_t_autograd_int) + 1e-12)
            # Cast to a plain bool: numpy.bool_ is not JSON serializable.
            derivative_stable = bool(max(err_x, err_t) < 0.5)
        else:
            derivative_stable = None
    except Exception:
        derivative_stable = None

    # ------------------------------------------------------------------
    # Candidate library (restricted by default to avoid overfitting)
    if job_id:
        processing_status[job_id] = {
            "stage": "discovery",
            "progress": "40%",
            "message": "📚 Building candidate term library..."
        }

    library = {}
    # Base terms
    library['u'] = u_np
    library['u_x'] = derivs['u_x'].detach().numpy().flatten()
    library['u_xx'] = derivs['u_xx'].detach().numpy().flatten()
    library['u_xxx'] = derivs['u_xxx'].detach().numpy().flatten()
    # Nonlinear terms
    library['u*u_x'] = u_np * library['u_x']
    # Optional higher-order nonlinearities (commented for now)
    library['u²'] = u_np ** 2
    # library['u³'] = u_np ** 3

    # Names and full design matrix
    term_names = list(library.keys())
    X_full = np.column_stack([library[name] for name in term_names])

    # Exclude the domain edges, unless that would leave too few points
    keep = interior_mask(x_data, t_data)
    if keep.sum() >= max(25, len(keep) // 2):
        X_full, u_t_np = X_full[keep], u_t_np[keep]

    if job_id:
        processing_status[job_id] = {
            "stage": "discovery",
            "progress": "50%",
            "message": f"📊 Running sparse regression on {len(term_names)} candidate terms..."
        }

    rng = np.random.default_rng(seed)
    support = None  # set when terms are chosen by cross-validation
    if threshold is None:
        if len(u_t_np) >= 25:
            support, threshold, cv_residual = select_support(X_full, u_t_np, rng)
            print(f"Selected {int(support.sum())} terms by cross-validation "
                  f"(threshold {threshold:.3f}, CV residual {cv_residual:.4f})", flush=True)
        else:
            threshold = 0.05  # too few points to cross-validate

    # ------------------------------------------------------------------
    # Bootstrap stability analysis
    n = len(u_t_np)
    selection_counts = {name: 0 for name in term_names}
    coeff_hist = {name: [] for name in term_names}
    for b in range(max(1, bootstrap_samples)):
        # Random subset indices
        idx = rng.choice(n, size=int(sample_ratio * n), replace=False)
        X_sub = X_full[idx]
        y_sub = u_t_np[idx]
        coeffs_b = stlsq(X_sub, y_sub, threshold)
        # Record selections and values
        for name, coeff in zip(term_names, coeffs_b):
            if coeff != 0:
                selection_counts[name] += 1
                coeff_hist[name].append(coeff)

    stability_freq = {name: selection_counts[name] / max(1, bootstrap_samples) for name in term_names}
    coeff_std = {name: (float(np.std(coeff_hist[name])) if len(coeff_hist[name]) > 1 else 0.0)
                 for name in term_names}

    # ------------------------------------------------------------------
    # Final coefficients using all regression points
    if support is not None:
        final_coeffs = np.zeros(len(term_names))
        final_coeffs[support], *_ = np.linalg.lstsq(X_full[:, support], u_t_np, rcond=None)
    else:
        final_coeffs = stlsq(X_full, u_t_np, threshold)
    final_active_coeffs = {}
    active_terms_list = []
    for name, coeff in zip(term_names, final_coeffs):
        if coeff != 0:
            final_active_coeffs[name] = float(coeff)
            sign = "+" if coeff > 0 else ""
            active_terms_list.append(f"{sign}{coeff:.6f}*{name}")

    if active_terms_list:
        equation_str = "u_t = " + " ".join(active_terms_list).replace("+ -", "- ")
    else:
        equation_str = "u_t = 0 (no significant terms found)"

    # ------------------------------------------------------------------
    # Compute R² on the regression points using only active terms
    if len(final_active_coeffs) > 0:
        active_idx = [i for i, name in enumerate(term_names) if name in final_active_coeffs]
        X_active = X_full[:, active_idx]
        coeffs_vec = np.array([final_active_coeffs[term_names[i]] for i in active_idx])
        u_t_pred = X_active @ coeffs_vec
    else:
        u_t_pred = np.zeros_like(u_t_np)
    ss_res = np.sum((u_t_np - u_t_pred)**2)
    ss_tot = np.sum((u_t_np - np.mean(u_t_np))**2)
    r_squared = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0

    if job_id:
        active_count = len(final_active_coeffs)
        if active_count == 0:
            message = "⚠️ No significant terms found - data may be too noisy"
        elif active_count > 8:
            message = f"⚠️ Found {active_count} terms - equation may be overfitting"
        else:
            message = f"🎯 Equation discovered! Found {active_count} active term{'s' if active_count != 1 else ''}"
        processing_status[job_id] = {
            "stage": "discovery",
            "progress": "100%",
            "message": message
        }

    return equation_str, final_active_coeffs, r_squared, term_names, stability_freq, coeff_std, derivative_stable

def create_visualization(model, x_data, t_data, u_data, losses, 
                        equation_str, coefficients, r_squared, job_id):
    """Create visualization of results with discovered equation"""
    fig, axes = plt.subplots(2, 2, figsize=(15, 10))
    
    # Training loss
    axes[0, 0].plot(losses)
    axes[0, 0].set_xlabel('Epoch')
    axes[0, 0].set_ylabel('Loss')
    axes[0, 0].set_title('Training Loss')
    axes[0, 0].set_yscale('log')
    axes[0, 0].grid(True)
    
    # True solution
    x_unique = np.unique(x_data)
    t_unique = np.unique(t_data)
    u_true = u_data.reshape(len(t_unique), len(x_unique))
    
    im1 = axes[0, 1].contourf(x_unique, t_unique, u_true, levels=50, cmap='hot')
    axes[0, 1].set_xlabel('x')
    axes[0, 1].set_ylabel('t')
    axes[0, 1].set_title('Input Data')
    plt.colorbar(im1, ax=axes[0, 1])
    
    # PINN prediction
    x_tensor = torch.tensor(x_data, dtype=torch.float32).reshape(-1, 1)
    t_tensor = torch.tensor(t_data, dtype=torch.float32).reshape(-1, 1)
    
    with torch.no_grad():
        u_pred = model(x_tensor, t_tensor).numpy().flatten()
    
    u_pred_grid = u_pred.reshape(len(t_unique), len(x_unique))
    im2 = axes[1, 0].contourf(x_unique, t_unique, u_pred_grid, levels=50, cmap='hot')
    axes[1, 0].set_xlabel('x')
    axes[1, 0].set_ylabel('t')
    axes[1, 0].set_title('PINN Prediction')
    plt.colorbar(im2, ax=axes[1, 0])
    
    # Discovered equation
    axes[1, 1].axis('off')
    
    # Format equation nicely
    eq_display = equation_str.replace('u_t', '∂u/∂t')
    eq_display = eq_display.replace('u_xx', '∂²u/∂x²')
    eq_display = eq_display.replace('u_xxx', '∂³u/∂x³')
    eq_display = eq_display.replace('u_tt', '∂²u/∂t²')
    eq_display = eq_display.replace('u_xt', '∂²u/∂x∂t')
    eq_display = eq_display.replace('u_x', '∂u/∂x')
    eq_display = eq_display.replace('*', '·')
    
    # Build coefficient table
    coeff_lines = []
    for term, coeff in sorted(coefficients.items(), key=lambda x: abs(x[1]), reverse=True):
        coeff_lines.append(f"  {term:8s} = {coeff:+.6f}")
    
    coeff_text = "\n".join(coeff_lines[:5])  # Show top 5 terms
    if len(coefficients) > 5:
        coeff_text += f"\n  ... and {len(coefficients) - 5} more"
    
    equation_text = f"""
DISCOVERED EQUATION
{'='*45}

{eq_display}

R² Score: {r_squared:.6f}

Active Coefficients:
{coeff_text}

{'✓ Equation discovered!' if coefficients else '⚠ No significant terms'}
    """
    
    axes[1, 1].text(0.05, 0.5, equation_text, fontsize=11, family='monospace',
                     verticalalignment='center', wrap=True)
    
    plt.tight_layout()
    output_path = RESULTS_DIR / f"{job_id}.png"
    plt.savefig(output_path, dpi=150, bbox_inches='tight')
    plt.close()
    
    return f"results/{job_id}.png"

# API Models
class JobStatus(BaseModel):
    id: str
    status: str
    dataset_name: str
    created_at: str
    completed_at: Optional[str] = None
    error: Optional[str] = None
    result: Optional[dict] = None

# Background task for training
def process_job(job_id: str, filepath: str):
    """Background task to process uploaded data"""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    try:
        # Update status to processing
        c.execute("UPDATE jobs SET status = 'processing' WHERE id = ?", (job_id,))
        conn.commit()
        
        # Load data
        df = pd.read_csv(filepath)
        
        df = validate_dataset(df)

        x_data = df['x'].values
        t_data = df['t'].values
        u_data = df['u'].values
        
        # Train PINN
        model, losses = train_pinn_on_data(x_data, t_data, u_data, job_id=job_id)
        
        # Discover equation (using all available data)
        # The discover_equation function returns additional stability information in this version:
        # equation_str: string representation of the PDE
        # coefficients: dictionary of active term coefficients
        # r_squared: goodness of fit
        # all_terms: list of all candidate terms considered
        # stability_freq: selection frequency of each term across bootstrap samples
        # coeff_std: standard deviation of coefficients across bootstrap samples
        # derivative_stable: boolean indicating whether finite difference derivatives agree with autograd
        equation_str, coefficients, r_squared, all_terms, stability_freq, coeff_std, derivative_stable = discover_equation(
            model, x_data, t_data, job_id=job_id
        )
        
        # Persist the training trace so completed jobs can still show the network
        if job_id in live_runs:
            try:
                trace_path(job_id).write_text(json.dumps(live_runs[job_id]))
            except OSError as exc:
                print(f"Could not save training trace: {exc}", flush=True)

        # Create visualization
        viz_path = create_visualization(model, x_data, t_data, u_data, losses, 
                                       equation_str, coefficients, r_squared, job_id)
        
        # Compute final error
        x_tensor = torch.tensor(x_data, dtype=torch.float32).reshape(-1, 1)
        t_tensor = torch.tensor(t_data, dtype=torch.float32).reshape(-1, 1)
        with torch.no_grad():
            u_pred = model(x_tensor, t_tensor).numpy().flatten()
        mse = np.mean((u_data - u_pred)**2)
        
        # Assess quality of discovered equation.
        # Base classification on r_squared and number of active terms. We further penalize if the
        # derivative stability check fails or if many active terms have low bootstrap frequency.
        num_terms = len(coefficients)
        # Start with a base quality determined by fit and sparsity
        if r_squared > 0.95 and num_terms <= 3:
            quality = "excellent"
        elif r_squared > 0.85 and num_terms <= 5:
            quality = "good"
        elif r_squared > 0.70:
            quality = "fair"
        else:
            quality = "poor"

        # Penalize quality if derivatives appear unstable
        if derivative_stable is False:
            # degrade by one level
            if quality == "excellent":
                quality = "good"
            elif quality == "good":
                quality = "fair"
            else:
                quality = "poor"

        # Penalize if active terms have low bootstrap selection frequency (<0.6)
        unstable_terms = [name for name in coefficients.keys() if stability_freq.get(name, 1.0) < 0.6]
        if unstable_terms:
            # degrade by one level
            if quality == "excellent":
                quality = "good"
            elif quality == "good":
                quality = "fair"
            else:
                quality = "poor"

        # Assemble result dictionary with extended metrics
        result = {
            "equation": equation_str,
            "coefficients": coefficients,
            "r_squared": float(r_squared),
            "mse": float(mse),
            "final_loss": float(losses[-1]),
            "epochs": TRAINING_EPOCHS,
            "lbfgs_steps": LBFGS_STEPS,
            "terms_tested": all_terms,
            "visualization": viz_path,
            "quality": quality,
            "num_terms": num_terms,
            "stability_freq": stability_freq,
            "coeff_std": coeff_std,
            "derivative_stable": derivative_stable
        }
        
        result_json = json.dumps(result)
        print(f"Storing result (length: {len(result_json)} chars): {result_json[:200]}...", flush=True)
        
        c.execute("""
            UPDATE jobs 
            SET status = 'completed', 
                completed_at = ?,
                result_data = ?
            WHERE id = ?
        """, (datetime.now().isoformat(), result_json, job_id))
        conn.commit()
        
        print(f"✅ Job {job_id} completed successfully", flush=True)
        print(f"   Equation: {equation_str}", flush=True)
        print(f"   R²: {r_squared:.6f}", flush=True)
        print(f"   Active terms: {len(coefficients)}", flush=True)
        
    except Exception as e:
        error_msg = f"{type(e).__name__}: {str(e)}"
        print(f"❌ Job {job_id} failed: {error_msg}", flush=True)
        import traceback
        traceback.print_exc()
        
        try:
            c.execute("""
                UPDATE jobs 
                SET status = 'failed', 
                    error = ?,
                    completed_at = ?
                WHERE id = ?
            """, (error_msg, datetime.now().isoformat(), job_id))
            conn.commit()
        except Exception as db_error:
            print(f"❌ Failed to update job status: {db_error}", flush=True)
    
    finally:
        conn.close()

# API Endpoints
@app.get("/health")
@app.get("/api/health")
async def health_check():
    """Return basic service, database, and local storage health."""
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM jobs")
        job_count = c.fetchone()[0]
        conn.close()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    return {
        "status": "healthy",
        "service": "PhysForge Simplified",
        "version": app.version,
        "database": "ok",
        "job_count": job_count,
        "storage": {
            "uploads": UPLOAD_DIR.exists(),
            "results": RESULTS_DIR.exists(),
            "static": STATIC_DIR.exists(),
        },
    }

@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve the main web interface."""
    candidates = [
        STATIC_DIR / "index.html",
        BASE_DIR / "index.html",
        Path.cwd() / "static" / "index.html",
        Path.cwd() / "index.html",
    ]
    for path in candidates:
        if path.exists():
            return FileResponse(path)

    raise HTTPException(
        status_code=500,
        detail="UI file not found. Expected static/index.html or index.html.",
    )

def create_job(background_tasks: BackgroundTasks, contents: bytes, dataset_name: str):
    """Save a CSV, record a queued job and schedule processing."""
    job_id = str(uuid.uuid4())

    filepath = UPLOAD_DIR / f"{job_id}.csv"
    with open(filepath, "wb") as f:
        f.write(contents)

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        INSERT INTO jobs (id, status, dataset_name, created_at)
        VALUES (?, ?, ?, ?)
    """, (job_id, "queued", dataset_name, datetime.now().isoformat()))
    conn.commit()
    conn.close()

    # Start background processing
    background_tasks.add_task(process_job, job_id, filepath)

    return {"job_id": job_id, "status": "queued"}


@app.post("/api/upload")
async def upload_file(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    """Upload a dataset and start training"""
    filename = file.filename or ""
    if not filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported")
    contents = await file.read()
    return create_job(background_tasks, contents, file.filename)


@app.get("/api/samples")
async def list_samples():
    """Bundled sample datasets and the equations that generated them."""
    return [
        {"id": key, "title": info["title"], "file": info["file"], "equation": info["equation"]}
        for key, info in SAMPLE_DATASETS.items()
        if (BASE_DIR / info["file"]).exists()
    ]


@app.post("/api/samples/{sample_id}/run")
async def run_sample(sample_id: str, background_tasks: BackgroundTasks):
    """Start a job on one of the bundled sample datasets."""
    info = SAMPLE_DATASETS.get(sample_id)
    if info is None or not (BASE_DIR / info["file"]).exists():
        raise HTTPException(status_code=404, detail="Sample not found")
    contents = (BASE_DIR / info["file"]).read_bytes()
    return create_job(background_tasks, contents, info["file"])

@app.get("/api/jobs/{job_id}")
async def get_job_status(job_id: str):
    """Get status of a training job"""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,))
    row = c.fetchone()
    conn.close()
    
    if not row:
        raise HTTPException(status_code=404, detail="Job not found")
    
    result_data = json.loads(row[6]) if row[6] else None
    
    # Add real-time processing status if available
    processing_info = processing_status.get(job_id, None)
    
    return {
        "id": row[0],
        "status": row[1],
        "dataset_name": row[2],
        "created_at": row[3],
        "completed_at": row[4],
        "error": row[5],
        "result": result_data,
        "processing": processing_info  # Real-time progress
    }

@app.get("/api/jobs/{job_id}/progress")
async def get_job_progress(job_id: str):
    """Get real-time processing progress for a job"""
    if job_id in processing_status:
        return processing_status[job_id]
    return {"stage": "unknown", "progress": "N/A", "message": "No progress data available"}

@app.get("/api/jobs/{job_id}/live")
async def get_job_live(job_id: str, network_version: int = -1):
    """Training trace for the UI: loss history and the latest weights.

    The weight snapshot is only included when its version is newer than
    ``network_version`` (the version the client already has).
    """
    trace = load_trace(job_id)
    status = processing_status.get(job_id)
    if trace is None and status is None:
        raise HTTPException(status_code=404, detail="No training trace for this job")
    trace = trace or {}
    version = int(trace.get("network_version", 0))
    return {
        "stage": (status or {}).get("stage"),
        "message": (status or {}).get("message"),
        "progress": (status or {}).get("progress"),
        "epochs": TRAINING_EPOCHS,
        "phase": trace.get("phase"),
        "losses": list(trace.get("losses", [])),
        "network_version": version,
        "network": trace.get("network") if version > network_version else None,
    }


def downsample_grid(values, max_points):
    """Indices that thin a sorted axis to at most max_points (keeping the ends)."""
    n = len(values)
    if n <= max_points:
        return np.arange(n)
    return np.unique(np.linspace(0, n - 1, max_points).round().astype(int))


@app.get("/api/jobs/{job_id}/data")
async def get_job_data(job_id: str, max_points: int = 96):
    """The job's dataset, thinned for plotting.

    Gridded data is returned as a (t, x) matrix; scattered data as a random
    subsample of points.
    """
    filepath = UPLOAD_DIR / f"{job_id}.csv"
    if not filepath.exists():
        raise HTTPException(status_code=404, detail="Dataset not found")
    try:
        df = validate_dataset(pd.read_csv(filepath))
    except (ValueError, pd.errors.ParserError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    max_points = int(np.clip(max_points, 8, 256))

    xs, ts = np.unique(df["x"].values), np.unique(df["t"].values)

    def evenly_spaced(values):
        steps = np.diff(values)
        return len(values) < 3 or np.allclose(steps, steps.mean(), rtol=1e-3, atol=0)

    # The UI draws a grid as equal-sized pixels, so only uniform grids are sent
    # as one; anything else is sent as points drawn at their true positions.
    if len(xs) * len(ts) == len(df) and evenly_spaced(xs) and evenly_spaced(ts):
        table = df.pivot_table(index="t", columns="x", values="u")
        if not table.isnull().any().any():
            xi, ti = downsample_grid(xs, max_points), downsample_grid(ts, max_points)
            grid = table.values[np.ix_(ti, xi)]
            return {
                "grid": True,
                "x": xs[xi].tolist(),
                "t": ts[ti].tolist(),
                "u": grid.tolist(),
                "n_points": int(len(df)),
            }

    rng = np.random.default_rng(0)
    keep = rng.choice(len(df), size=min(len(df), max_points * max_points // 2), replace=False)
    sample = df.iloc[np.sort(keep)]
    return {
        "grid": False,
        "x": sample["x"].tolist(),
        "t": sample["t"].tolist(),
        "u": sample["u"].tolist(),
        "n_points": int(len(df)),
    }


@app.get("/api/jobs")
async def list_jobs():
    """List all jobs"""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, status, dataset_name, created_at, completed_at FROM jobs ORDER BY created_at DESC")
    rows = c.fetchall()
    conn.close()
    
    jobs = []
    for row in rows:
        jobs.append({
            "id": row[0],
            "status": row[1],
            "dataset_name": row[2],
            "created_at": row[3],
            "completed_at": row[4]
        })
    
    return jobs

@app.get("/api/results/{job_id}/visualization")
async def get_visualization(job_id: str):
    """Get visualization image for a completed job"""
    viz_path = RESULTS_DIR / f"{job_id}.png"
    if not os.path.exists(viz_path):
        raise HTTPException(status_code=404, detail="Visualization not found")
    return FileResponse(viz_path, media_type="image/png")

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    print("="*60)
    print("Starting PhysForge...")
    print("="*60)
    print(f"Open your browser to: http://localhost:{port}")
    print("="*60)
    uvicorn.run(app, host="0.0.0.0", port=port)
