"""
Reference solvers for generating PhysForge sample datasets.

Equations of the form u_t = L u + N(u) are solved on a fine periodic grid with
a Fourier pseudo-spectral discretisation and the fourth-order exponential time
differencing scheme ETDRK4 (Kassam & Trefethen, 2005), which handles the stiff
linear term (u_xx, u_xxx) exactly. The fine solution is then subsampled onto
the coarse output grid, so each published CSV samples the PDE solution rather
than the solution of a coarse finite-difference scheme.
"""

import numpy as np


def solve_periodic(x_min, x_max, n_fine, u0_fn, t_eval, linear_symbol, nonlinear_rhs,
                   steps_per_output=200):
    """Solve u_t = L u + N(u, u_x) on the periodic domain [x_min, x_max).

    Args:
        x_min, x_max: Domain bounds (x_max is identified with x_min).
        n_fine: Number of Fourier modes / fine grid points.
        u0_fn: Callable giving the initial condition on the fine grid.
        t_eval: Uniformly spaced output times, starting at the initial time.
        linear_symbol: Callable k -> Fourier symbol of L (e.g. -nu*k**2).
        nonlinear_rhs: Callable (u, u_x) -> N in physical space.
        steps_per_output: ETDRK4 steps between consecutive output times.

    Returns:
        x_fine with shape (n_fine,), u with shape (len(t_eval), n_fine).
    """
    t_eval = np.asarray(t_eval, dtype=float)
    length = x_max - x_min
    x = x_min + length * np.arange(n_fine) / n_fine
    k = 2 * np.pi * np.fft.fftfreq(n_fine, d=length / n_fine)
    dealias = np.abs(k) < (2 / 3) * np.max(np.abs(k))

    def nonlinear_hat(v_hat):
        u = np.real(np.fft.ifft(v_hat))
        u_x = np.real(np.fft.ifft(1j * k * v_hat))
        return np.fft.fft(nonlinear_rhs(u, u_x)) * dealias

    h = (t_eval[1] - t_eval[0]) / steps_per_output
    lin = linear_symbol(k)
    E, E2 = np.exp(h * lin), np.exp(h * lin / 2)

    # ETDRK4 coefficients via contour integrals (avoids cancellation error)
    m = 32
    roots = np.exp(1j * np.pi * (np.arange(1, m + 1) - 0.5) / m)
    LR = h * lin[:, None] + roots[None, :]
    Q = h * np.mean((np.exp(LR / 2) - 1) / LR, axis=1)
    f1 = h * np.mean((-4 - LR + np.exp(LR) * (4 - 3 * LR + LR**2)) / LR**3, axis=1)
    f2 = h * np.mean((2 + LR + np.exp(LR) * (-2 + LR)) / LR**3, axis=1)
    f3 = h * np.mean((-4 - 3 * LR - LR**2 + np.exp(LR) * (4 - LR)) / LR**3, axis=1)

    v = np.fft.fft(u0_fn(x))
    out = [np.real(np.fft.ifft(v))]
    for _ in range(len(t_eval) - 1):
        for _ in range(steps_per_output):
            Nv = nonlinear_hat(v)
            a = E2 * v + Q * Nv
            Na = nonlinear_hat(a)
            b = E2 * v + Q * Na
            Nb = nonlinear_hat(b)
            c = E2 * a + Q * (2 * Nb - Nv)
            Nc = nonlinear_hat(c)
            v = E * v + Nv * f1 + 2 * (Na + Nb) * f2 + Nc * f3
        out.append(np.real(np.fft.ifft(v)))

    u = np.array(out)
    if not np.isfinite(u).all():
        raise RuntimeError("PDE solve diverged; reduce the time step")
    return x, u
