#!/bin/sh
# Copy TensorFlow.js files into web/prototype/vendor/ (git-ignored) so the
# benchmark runs offline. Without them the page loads TF.js from jsDelivr.
set -e
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
(cd "$tmp" && npm init -y >/dev/null && npm i --silent @tensorflow/tfjs@4.22.0 @tensorflow/tfjs-backend-wasm@4.22.0)
mkdir -p vendor
cp "$tmp"/node_modules/@tensorflow/tfjs/dist/tf.min.js vendor/
cp "$tmp"/node_modules/@tensorflow/tfjs-backend-wasm/dist/tf-backend-wasm.min.js "$tmp"/node_modules/@tensorflow/tfjs-backend-wasm/dist/*.wasm vendor/
echo "vendored into $(pwd)/vendor"
