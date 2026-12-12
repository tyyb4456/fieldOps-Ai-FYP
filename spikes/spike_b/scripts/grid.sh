#!/bin/sh
# Chunk-size / overlap comparison with local embeddings. Run from spikes/spike_b.
PY=.venv/Scripts/python.exe
for c in "500 75" "1000 0" "1500 200" "1000 150"; do set -- $c
  $PY -I scripts/build_index.py "$PWD" pymupdf4llm $1 $2 2>/dev/null | tail -1
  $PY -I scripts/run_eval.py "$PWD" pymupdf4llm_$1_$2 2>/dev/null | grep '^{'
done
$PY -I scripts/run_eval.py "$PWD" pymupdf4llm_1000_150 --fts full 2>/dev/null | grep '^{'
$PY -I scripts/rerank.py "$PWD" 2>&1 | tail -1
echo GRID_DONE
