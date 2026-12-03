#!/bin/bash
# Changes: checksum-pinned standalone Python with frozen runtime dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."
build="$PWD/build"
python="$build/python/bin/python3"
archive="$build/cpython-3.12.16+20261026-aarch64-apple-darwin-install_only.tar.gz"
sha256="fbf4afef53c2a6b72bb741bc06d5671a9dfaf87bd84e5aa73ac9b3d0d589f14e"
url="https://github.com/astral-sh/python-build-standalone/releases/download/20261026/$(basename "$archive")"

if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "Build requires an Apple Silicon Mac." >&2
  exit 1
fi
mkdir -p "$build"
if [[ ! -f "$archive" ]]; then
  curl --fail --location --retry 3 "$url" -o "$archive.partial"
  mv "$archive.partial" "$archive"
fi
echo "$sha256  $archive" | shasum -a 256 --check
# Recreate the prefix so removed lock dependencies cannot survive a rebuild.
rm -rf "$build/python"
tar -xzf "$archive" -C "$build"
(
  cd ../pipeline
  env -u PYTHONPATH uv export --frozen --no-dev --no-hashes --no-emit-project > "$build/runtime-requirements.txt"
)
env -u PYTHONPATH uv pip install --python "$python" -r "$build/runtime-requirements.txt"
# Prune packages that only back TotalSegmentator's report/preview subcommands
# (totalseg_{aorta,pulmonary,spine}_report, preview). They are never invoked by
# BronchoRoute, which only runs lung_vessels / total_v2 inference. Removing them
# keeps the ~340 MB vtk/fury stack (and report-only imgkit/xvfbwrapper/uharfbuzz)
# out of the bundled python. All required inference deps (torch, pandas, pyarrow,
# onnxruntime, skimage, matplotlib) stay — pandas is imported at module-load on
# the nnUNet prediction path, so it cannot be pruned.
PRUNE_PKGS="vtk vtkmodules fury aiohttp pygltflib imgkit xvfbwrapper uharfbuzz"
env -u PYTHONPATH uv pip uninstall --python "$python" $PRUNE_PKGS
# Inline guard: the bundled sidecar modules must still import after the prune.
# Exit non-zero so a prune that breaks the segmentation chain fails the build.
env -u PYTHONPATH PYTHONNOUSERSITE=1 "$python" - <<'PY'
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.getcwd()), "pipeline"))
for mod in ("paths", "run_totalsegmentator", "import_dicom", "build_graph",
            "estimated_airway", "nodule_candidates", "nodule_contours",
            "route_frame", "make_prototype_data", "review_signoff", "series_rule",
            "snomed", "repo_root", "atomic_json", "run_nodules",
            "build_endoluminal_web"):
    __import__(mod)
for heavy in ("vtk", "fury", "aiohttp", "pygltflib"):
    if heavy in sys.modules:
        sys.exit(f"prune failed: {heavy} still importable")
print("prune guard OK: bundled pipeline imports, fury family gone")
PY
# Torch dead weight: C++ headers (include/, ~61 MB) are build-time only and
# protoc* compilers (~8 MB) are never invoked by inference. The libtorch core
# (~337 MB libtorch_cpu.dylib) is the compute engine and cannot be removed —
# TotalSegmentator 3.0 has no onnxruntime inference path, so torch must stay.
rm -rf "$build/python/lib/python3.12/site-packages/torch/include" \
       "$build/python/lib/python3.12/site-packages/torch/bin/protoc" \
       "$build/python/lib/python3.12/site-packages/torch/bin/protoc-3.13.0.0"
env -u PYTHONPATH PYTHONNOUSERSITE=1 "$python" - <<'PY'
import torch
x = torch.randn(1, 3, 16, 16, 16)
y = torch.nn.Conv3d(3, 4, 3, padding=1)(x)
assert tuple(y.shape) == (1, 4, 16, 16, 16)
print("torch guard OK: libtorch computes after header/protoc trim")
PY
env -u PYTHONPATH PYTHONNOUSERSITE=1 "$python" -m compileall -q "$build/python"
"$python" --version
du -sh "$build/python" "$archive"
