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

# Apply this because it's not out in a proper versioned release yet: https://github.com/mflux-community/mflux/pull/890/changes#diff-50c5021f97a766c1bda534e3adfd74b18414ce7d5bcb5be9c1b9c5a6d3aa9817R9
cd .venv/lib/python3.12/site-packages/mflux/ && patch -p3 < ../../../../../issue890.diff
