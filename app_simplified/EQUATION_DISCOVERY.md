# Equation Discovery - Technical Details

## What Changed

PhysForge now uses **equation-agnostic discovery** instead of assuming a specific PDE form.

### Before (Limited)
- Assumed heat equation: `u_t = α·u_xx`
- Only discovered one coefficient
- Couldn't detect nonlinear terms

### After (Comprehensive)
- Discovers arbitrary PDEs from library of terms
- Detects linear, nonlinear, and higher-order terms
- Uses sparse regression (SINDy-style approach)

---

## Supported Term Library

### Linear Terms
- `u` - Solution itself
- `u_x` - First spatial derivative (∂u/∂x)
- `u_t` - Time derivative (∂u/∂t) - **This is the target**

### Second Derivatives
- `u_xx` - Second spatial derivative (∂²u/∂x²)
- `u_tt` - Second time derivative (∂²u/∂t²)
- `u_xt` - Mixed derivative (∂²u/∂x∂t)

### Higher Derivatives
- `u_xxx` - Third spatial derivative (∂³u/∂x³)

### Nonlinear Terms
- `u²` - Quadratic term
- `u³` - Cubic term
- `u*u_x` - Convection term (Burgers equation)
- `u*u_xx` - Coupled term
- `u_x²` - Squared gradient

---

## Algorithm Overview

### 1. Data-Driven Training
```python
# Fit the neural surrogate to the data only
loss = mean(((u_pred - u) / std(u)) ** 2)
```
- Inputs are scaled to [-1, 1] and the output is standardised inside the model,
  so autograd derivatives come out in the data's own units
- No derivative penalty: penalising u_t or u_xx would bias the recovered
  coefficients towards zero
- Early stopping: 10% of points are held out, and the weights with the lowest
  validation loss are kept. On noisy data this stops the network from fitting
  the noise, which would make its second and third derivatives jagged
- No assumed equation form

### 2. Build Term Library
```python
library = {
    'u': u_values,
    'u_x': computed_derivatives,
    'u_xx': second_derivatives,
    'u²': u_values**2,
    'u*u_x': u_values * u_x_values,
    # ... etc
}
```

### 3. Sparse Regression
```python
# Fit: u_t = c1*u + c2*u_x + c3*u_xx + c4*u² + ...
coeffs = least_squares(library, u_t)

# Threshold small coefficients
coeffs[abs(coeffs) < threshold] = 0
```

### 4. Build Equation
Only keep terms with significant coefficients:
```
u_t = +0.010000*u_xx
```

---

## Examples of Discoverable Equations

### Heat/Diffusion Equation
```
u_t = α·u_xx
```
**Expected terms:** `u_xx` (positive coefficient)

### Burgers Equation
```
u_t = ν·u_xx - u·u_x
```
**Expected terms:** `u_xx` (positive), `u*u_x` (negative)

### Wave Equation (Second-order in time)
```
u_tt = c²·u_xx
```
**Target:** Would need to make `u_tt` the target instead of `u_t`

### Korteweg–de Vries (KdV)
```
u_t = α·u_xxx + β·u·u_x
```
**Expected terms:** `u_xxx`, `u*u_x`

### Reaction-Diffusion
```
u_t = α·u_xx + β·u - γ·u²
```
**Expected terms:** `u_xx`, `u`, `u²`

---

## Current Limitations

### 1. Single Field Only
- Current: `u(x,t)`
- Cannot discover coupled systems like:
  - `u_t = f(u, v, ...)`
  - `v_t = g(u, v, ...)`

### 2. 1D Spatial + Time
- Current: `(x, t) → u`
- For 2D/3D physics, would need:
  - `(x, y, t) → u`
  - Terms: `u_yy`, `u_xy`, etc.

### 3. Assumes `u_t` on Left-Hand Side
- Always solves for `u_t = ...`
- Wave equations with `u_tt` need modification

### 4. Sparsity Threshold
- Fixed at 5% of max coefficient
- Some equations need adaptive thresholding

---

## How It Works Technically

### Automatic Differentiation
```python
u = model(x, t)  # Forward pass
u_x = ∂u/∂x     # Automatic differentiation
u_xx = ∂²u/∂x²  # Chain rule
```

### Least Squares with Normalization
```python
# Scale each library column to unit RMS (terms have very different scales)
X_norm = X / rms(X)

# Fit normalized
coeffs_norm = lstsq(X_norm, y)
```

### Sparsity via Thresholding (in normalised space)
```python
# Repeat until the active set stops changing
active = abs(coeffs_norm) >= 0.05 * max(abs(coeffs_norm))
coeffs_norm = lstsq(X_norm[:, active], y)

# Report in physical units
coeffs = coeffs_norm / rms(X)
```

Thresholding happens on the normalised coefficients, which measure each term's
contribution to `u_t`. Thresholding raw coefficients is unit-dependent: a
diffusion coefficient of 0.01 multiplies a `u_xx` that can be O(100), and a
raw threshold would prune it.

### Choosing the Terms by Cross-Validation
```python
# 1. Drop points in the outer 5% of the x and t ranges
# 2. Run STLSQ at 40 thresholds from 0.005 to 0.9 -> candidate term sets
# 3. Score each set by its 5-fold cross-validated residual
#    ||u_t - prediction|| / ||u_t||, on held-out points
# 4. Keep the sparsest set within 0.02 of the best score
```

A single fixed threshold breaks down on noisy data. Noise in the surrogate's
derivatives lets nearly collinear terms (for example `u` and `u²` when u lies
in [0, 1]) take large opposite-sign coefficients. They barely improve the fit,
but they stay above any fixed relative threshold. Cross-validation drops terms
that don't improve predictions on held-out points. Passing `threshold=` to
`discover_equation` restores the fixed-threshold behaviour.

Surrogate derivatives are least reliable at the domain edges, where the
network is constrained from one side only, so those points are excluded from
the regression.

---

## Performance

### Computational Cost
- **Training:** 5000 Adam steps (learning rate decaying 1e-3 → 1e-5), then up
  to 1000 L-BFGS iterations in chunks of 50, both early-stopped on a 10%
  validation split. The loss is the data misfit only; derivatives are not
  penalised, because they are the regression inputs.
- **Discovery:** Uses all uploaded rows and the current candidate library
- **Total:** The bundled samples train in roughly 5–11 s each on a laptop CPU

### Memory Usage
- Feature matrix: `n_rows × 11` floats for the current library
- Model parameters: ~2,200 parameters (~9 KB)
- Minimal memory footprint

---

## Future Enhancements

### 1. Adaptive Library
- Auto-detect relevant terms based on data
- Add trigonometric terms for periodic solutions

### 2. Multi-Field Discovery
- Coupled systems: `[u, v, w]`
- Example: Lotka-Volterra, Navier-Stokes

### 3. Iterative Refinement
- Discover → Retrain with physics loss → Discover again
- Sequential Thresholded Least Squares (STRidge)

### 4. Symbolic Simplification
- Use SymPy to simplify discovered equations
- Factor common terms: `u·(u_x + u_xx)`

### 5. Uncertainty Quantification
- Bootstrap sampling for coefficient confidence intervals
- Bayesian sparse regression

---

## References

- **SINDy:** Brunton et al., "Discovering governing equations from data by sparse identification of nonlinear dynamical systems" (PNAS 2016)
- **PINNs:** Raissi et al., "Physics-informed neural networks" (JCP 2019)
- **PDE-FIND:** Rudy et al., "Data-driven discovery of partial differential equations" (Science Advances 2017)
