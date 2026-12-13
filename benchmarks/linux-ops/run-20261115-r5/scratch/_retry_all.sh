#!/bin/bash
# R5 失败条目重试：限流间歇性（R4 经验），等 3 分钟重跑一轮，不够再等再跑。
cd "$(dirname "$0")"
for round in 1 2 3; do
  n=$(ls *.00.json 2>/dev/null | wc -l)
  echo "=== 第 $round 轮前已有 $n/32 ==="
  if [ "$n" -ge 32 ]; then break; fi
  sleep 180
  bash _search_all.sh >> _retry_round$round.log 2>&1
done
echo "=== 重试结束，最终 $(ls *.00.json 2>/dev/null | wc -l)/32 ==="
