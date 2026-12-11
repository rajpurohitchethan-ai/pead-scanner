#!/bin/bash
# Clone the dailyfix candles next to the first download and run every 8-year study, each to its own output file.
set -e
SD=/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad
cd $SD
rm -rf daily8/candles2 daily8/series.pkl
git clone -q --depth 1 --branch research-daily2 https://github.com/rajpurohitchethan-ai/pead-scanner.git daily8/candles2
echo "first run $(ls daily8/candles | wc -l) files, fix run $(ls daily8/candles2 | wc -l) files"
python3 daily8.py | tee out_daily8.txt
for s in rs8y darvas8y base8y; do
  (timeout 3000 python3 $s.py > out_$s.txt 2>&1; echo "$s exit $?" >> out_$s.txt) &
done
wait
tail -3 out_*.txt
