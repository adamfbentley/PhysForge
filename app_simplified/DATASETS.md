# Sample Datasets for PhysForge

This directory contains three physics datasets from different regimes to test equation discovery:

## 📁 Available Datasets

### 1. Heat Equation (`sample_heat_equation.csv`)
**Physics:** Diffusion processes, thermal conduction

**Equation:**
```
∂u/∂t = α·∂²u/∂x²
```

**Parameters:**
- α (diffusion coefficient) = 0.01
- Domain: x ∈ [0, 1], t ∈ [0, 1]
- 2,500 data points (50×50 grid)

**Expected Discovery:**
- ✅ Linear second derivative: `u_xx` ≈ +0.01
- ❌ No nonlinear terms
- ❌ No higher-order derivatives

**Generate:**
```bash
python generate_sample_data.py
```

---

### 2. Burgers Equation (`sample_burgers_equation.csv`)
**Physics:** Fluid dynamics, shock formation, traffic flow

**Equation:**
```
∂u/∂t = ν·∂²u/∂x² - u·∂u/∂x
```

**Parameters:**
- ν (viscosity) = 0.1, initial condition u₀ = sin(2πx) + 0.5·sin(4πx)
- Domain: x ∈ [0, 1) periodic, t ∈ [0, 1]
- 3,264 data points (64 x-points × 51 times)
- Solved with a pseudo-spectral ETDRK4 solver on 256 points, then subsampled (`pde_solvers.py`)

**Expected Discovery:**
- ✅ Diffusion term: `u_xx` ≈ +0.1
- ✅ Nonlinear convection: `u*u_x` ≈ -1.0

ν is deliberately not smaller: at ν = 0.01 the steepening front becomes narrower
than the output grid spacing and the sampled data no longer satisfies the PDE.
The initial condition has two Fourier modes because a single decaying sine
satisfies u_xx = −4π²·u, which makes ν·u_xx indistinguishable from −c·u.

**Generate:**
```bash
python generate_burgers_data.py
```

---

### 3. Korteweg-de Vries Equation (`sample_kdv_equation.csv`)
**Physics:** Shallow water waves, solitons, plasma physics

**Equation:**
```
∂u/∂t = -6·u·∂u/∂x - ∂³u/∂x³
```

**Parameters:**
- Two solitons, u = (c/2)·sech²(√c/2·(x − x₀)), with c = 1 (x₀ = −12) and c = 0.25 (x₀ = −4)
- Domain: x ∈ [−20, 20) periodic, t ∈ [0, 20]
- 6,528 data points (128 x-points × 51 times)
- Solved with a pseudo-spectral ETDRK4 solver on 512 points, then subsampled

**Expected Discovery:**
- ✅ Nonlinear advection: `u*u_x` ≈ -6.0
- ✅ Third-order dispersion: `u_xxx` ≈ -1.0

**Why two solitons:** a single soliton is a travelling wave and satisfies
u_t = −c·u_x exactly, so it cannot distinguish KdV from pure advection. The
faster soliton overtakes the slower one during the recorded window, which
breaks that degeneracy.

**Generate:**
```bash
python generate_kdv_data.py
```

---

## 🧪 Testing Strategy

Upload each dataset to PhysForge and verify the discovered equations:

| Dataset | Expected Terms | Physics Type |
|---------|---------------|--------------|
| **Heat** | `u_xx` only | Pure diffusion |
| **Burgers** | `u_xx` + `u*u_x` | Diffusion + Convection |
| **KdV** | `u*u_x` + `u_xxx` | Advection + Dispersion |

### Success Criteria

1. **Correct terms identified** (non-zero coefficients)
2. **Spurious terms rejected** (zero or negligible coefficients)
3. **Coefficient accuracy** (within 10% of true values)
4. **R² score** > 0.95

---

## 📊 Comparison Table

| Property | Heat | Burgers | KdV |
|----------|------|---------|-----|
| **Linearity** | Linear | Nonlinear | Nonlinear |
| **Highest Derivative** | 2nd order | 2nd order | 3rd order |
| **Nonlinear Terms** | None | 1 (`u*u_x`) | 1 (`u*u_x`) |
| **Physical Process** | Diffusion | Diffusion + Shock | Dispersion + Soliton |
| **Solutions** | Smooth decay | Shocks | Traveling waves |

---

## 🔬 Physics Background

### Heat Equation
- Models: Temperature distribution, concentration diffusion
- Real-world: Heat transfer in solids, chemical diffusion
- Solution behavior: Smooth, always diffuses to equilibrium

### Burgers Equation
- Models: Gas dynamics, traffic flow, turbulence
- Real-world: Shock wave formation, highway traffic
- Solution behavior: Can form discontinuities (shocks)
- Connects to: Navier-Stokes equations (1D simplified)

### Korteweg-de Vries Equation
- Models: Shallow water waves, internal waves, plasma oscillations
- Real-world: Ocean waves, tsunami propagation
- Solution behavior: Solitons - stable localized waves
- Historical: First equation with exact multi-soliton solutions

---

## 💡 Tips for Testing

### 1. Start with Heat Equation
- Simplest case - only one term
- Validates basic PINN training works
- Should discover `u_xx ≈ 0.01` with R² > 0.99

### 2. Then Try Burgers
- Tests nonlinear term discovery
- Should find both `u_xx` and `u*u_x`
- Coefficients should be 0.1 and -1.0

### 3. Finally Test KdV
- Most challenging - third derivatives
- Should find `u*u_x` ≈ -6 and `u_xxx` ≈ -1
- Validates higher-order derivative computation

### Expected Training Times
- Heat: ~2 minutes
- Burgers: ~2-3 minutes (nonlinear is harder)
- KdV: ~2-3 minutes (higher-order derivatives)

---

## 📝 Notes

- Heat uses fixed (u = 0) boundaries; Burgers and KdV are periodic
- Grids: heat 50×50, Burgers 64×51, KdV 128×51 (x-points × times)
- `tests/test_sample_datasets.py` checks that each CSV satisfies its generating
  PDE, using finite differences on the published grid
- CSV format: `x, t, u` columns

## 🐛 Troubleshooting

**If discovery fails:**
1. Check R² score - should be > 0.90
2. Increase `TRAINING_EPOCHS` or `LBFGS_STEPS` in `app.py`
3. Verify CSV format (must have x, t, u columns)
4. Check for NaN values in data

**If wrong terms appear:**
1. Terms are chosen by cross-validation; pass a fixed `threshold=` to `discover_equation` to compare
2. Check whether the uploaded grid is dense enough for smooth derivative estimates
3. Check data quality (smooth derivatives)
