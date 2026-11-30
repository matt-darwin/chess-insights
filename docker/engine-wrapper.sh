#!/bin/sh
# Run the fastest Stockfish build this CPU supports.
# - /usr/local/bin/stockfish-avx2: official AVX2 build (x86-64 images only), ~2x faster NNUE
# - /usr/games/stockfish: Debian's generic build of the same version (fallback, and ARM)
if [ -x /usr/local/bin/stockfish-avx2 ] && grep -qw avx2 /proc/cpuinfo 2>/dev/null; then
  exec /usr/local/bin/stockfish-avx2 "$@"
fi
exec /usr/games/stockfish "$@"
