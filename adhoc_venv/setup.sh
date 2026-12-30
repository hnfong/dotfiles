#!/bin/bash

if [[ ! -d .venv ]]; then
    echo "run 'make setup' first"
    exit 1
fi

function realpath() {
    # implement with python
    python3 -c "import os,sys; print(os.path.realpath(sys.argv[1]))" "$1"
}

set -x
my_real_path=$(realpath "$(dirname "$0")")
cd ~/bin
ln -svf "$my_real_path"/bin/* .

# NOTE: the former issue890.diff patch (Pillow 13 _IntegralLike import) was
# merged upstream in mflux 0.24.0 (#890) — no longer needed as of mflux>=0.25.0.

# Cherry-pick of mflux PR #1077 (Ming-Image 0.2 Design support, commit 062cbec,
# by Yash-Tamboli) applied onto the released mflux 0.25.0 wheel. Re-apply after
# any `uv sync` that reinstalls mflux. Remove once 0.2 ships in a release.
cd .venv/lib/python3.12/site-packages && patch -p2 < ../../../../ming-0.2.patch || echo "ming-0.2.patch already applied or failed — check manually"
