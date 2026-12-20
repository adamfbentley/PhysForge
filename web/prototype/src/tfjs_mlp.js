// The same MLP in TensorFlow.js, for comparison with the hand-written engine.
// Weights can be copied from an MLP (src/mlp.js) so derivatives can be checked
// point by point. Derivatives use nested tf.grad (reverse-over-reverse).

export function makeTfModel(tf, mlp) {
  const S = mlp.sizes, vars = [];
  for (let l = 0; l < S.length - 1; l++) {
    // mlp.W[l] is [fout][fin]; tf wants [fin][fout]
    const fin = S[l], fout = S[l + 1], Wt = new Float32Array(fin * fout);
    for (let j = 0; j < fout; j++) for (let k = 0; k < fin; k++) Wt[k * fout + j] = mlp.W[l][j * fin + k];
    vars.push(tf.variable(tf.tensor2d(Wt, [fin, fout])), tf.variable(tf.tensor1d(Float32Array.from(mlp.b[l]))));
  }
  const c = mlp.inCenter, h = mlp.inHalf, mean = mlp.outMean, std = mlp.outStd;
  // z(x, t) in standardised output units; x, t are [N,1]
  const net = (x, t) => {
    let a = tf.concat([x.sub(c[0]).div(h[0]), t.sub(c[1]).div(h[1])], 1);
    for (let l = 0; l < vars.length; l += 2) {
      a = a.matMul(vars[l]).add(vars[l + 1]);
      if (l < vars.length - 2) a = a.tanh();
    }
    return a;
  };
  return { vars, net, mean, std, c, h };
}

export function tfTrainStep(tf, m, opt, x, t, uStd) {
  return opt.minimize(() => m.net(x, t).sub(uStd).square().mean(), true, m.vars);
}

// Nested tf.grad, kept to document the failure: in tfjs 4.22 the gradients of
// tanh, exp and sigmoid are written in terms of their saved outputs, so a
// second tf.grad either throws or (for tanh built from exp) returns wrong
// numbers without any error. See RESULTS.md.
export function tfDerivativesNested(tf, m, x, t) {
  return tf.tidy(() => {
    const f = (xx) => m.net(xx, t).sum();
    const g1 = tf.grad(f);
    const g2 = tf.grad((xx) => g1(xx).sum());
    const g3 = tf.grad((xx) => g2(xx).sum());
    const s = m.std;
    return { u_x: g1(x).mul(s), u_xx: g2(x).mul(s), u_xxx: g3(x).mul(s) };
  });
}

// Forward-mode Taylor jets in tf ops: no autodiff needed, works on every backend.
export function tfDerivatives(tf, m, x, t, c, h) {
  return tf.tidy(() => {
    const N = x.shape[0];
    let a = tf.concat([x.sub(c[0]).div(h[0]), t.sub(c[1]).div(h[1])], 1);
    let a1 = tf.concat([tf.fill([N, 1], 1 / h[0]), tf.zeros([N, 1])], 1);
    let a2 = tf.zerosLike(a), a3 = tf.zerosLike(a);
    let at = tf.concat([tf.zeros([N, 1]), tf.fill([N, 1], 1 / h[1])], 1);
    const V = m.vars;
    for (let l = 0; l < V.length; l += 2) {
      const W = V[l];
      let z = a.matMul(W).add(V[l + 1]), z1 = a1.matMul(W), z2 = a2.matMul(W), z3 = a3.matMul(W), zt = at.matMul(W);
      if (l < V.length - 2) {
        const y = z.tanh(), d1 = tf.scalar(1).sub(y.square()), d2 = y.mul(d1).mul(-2), d3 = d1.square().add(y.mul(d2)).mul(-2);
        a3 = d3.mul(z1.pow(3)).add(d2.mul(z1).mul(z2).mul(3)).add(d1.mul(z3));
        a2 = d2.mul(z1.square()).add(d1.mul(z2));
        a1 = d1.mul(z1); at = d1.mul(zt); a = y;
      } else { a = z; a1 = z1; a2 = z2; a3 = z3; at = zt; }
    }
    const s = m.std;
    return { u: a.mul(s).add(m.mean), u_x: a1.mul(s), u_xx: a2.mul(s), u_xxx: a3.mul(s), u_t: at.mul(s) };
  });
}
