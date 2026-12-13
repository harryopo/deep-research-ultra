#!/bin/bash
# R7 失败条目重试：限流间歇性，等 3 分钟重跑一轮（已有有效结果的会被覆盖重跑也行——成本低）。
cd "$(dirname "$0")"
for round in 1 2 3; do
  n=0
  for f in *.00.json; do
    [ -s "$f" ] && python -c "
import json,sys
try:
    d=json.load(open('$f',encoding='utf-8'))
    sys.exit(0 if d.get('results') else 1)
except Exception: sys.exit(1)
" && n=$((n+1))
  done
  echo "=== 第 $round 轮前有效 $n/12 ==="
  if [ "$n" -ge 12 ]; then break; fi
  sleep 180
  bash _search.sh >> _retry_round$round.log 2>&1
done
echo "=== 重试结束 ==="
ls *.00.json 2>/dev/null | wc -l
