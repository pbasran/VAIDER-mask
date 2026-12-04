#!/bin/bash
# First run creates a private Python environment in your home folder (~/.vaider/envs/VAIDER-mask) and installs pydicom, numpy,
# and the image decoders ultrasound mode needs (Pillow, pylibjpeg). Older installs get the decoders added on the next start.
ENV="$HOME/.vaider/envs/VAIDER-mask"
PKGS="pydicom>=3 numpy pillow pylibjpeg pylibjpeg-libjpeg pylibjpeg-openjpeg"
cd "$(dirname "$0")/scripts" || exit 1
if [ ! -x "$ENV/bin/python" ]; then
  echo "First run: setting up environment (needs internet once)..."
  python3 -m venv "$ENV" || { echo "Could not create environment. Is Python 3 installed?"; exit 1; }
  "$ENV/bin/python" -m pip install --quiet $PKGS || { echo "Install failed."; rm -rf "$ENV"; exit 1; }
fi
if ! "$ENV/bin/python" -c "import pydicom, numpy, PIL, pylibjpeg, libjpeg, openjpeg; assert int(pydicom.__version__.split('.')[0]) >= 3" 2>/dev/null; then
  echo "Adding image decoders for ultrasound mode (needs internet once)..."
  "$ENV/bin/python" -m pip install --quiet --upgrade $PKGS || echo "Could not install the decoders. CT and X-ray mode still work; ultrasound mode needs them."
fi
"$ENV/bin/python" server.py
