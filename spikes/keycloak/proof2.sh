#!/bin/sh
# Proof 2: memory and startup of the whole stack. Deletes and recreates the
# hr-kc-proof volumes. Container limits add up to 5.75 GB, so an 8 GB host
# keeps 2.25 GB for the OS, Docker and headroom. Swap is off for each container.
set -eu
cd "$(dirname "$0")"
export RATE_EVENTS=1000000
dc="docker compose --profile client"
svcs="db web keycloak api caddy"
mkdir -p results

now() { date +%s.%N; }
ready() { # start time -> seconds until each service is healthy (caddy: serves /spike/health)
  for s in db api web keycloak; do
    until [ "$(docker inspect -f '{{.State.Health.Status}}' "hr-kc-proof-$s-1" 2>/dev/null)" = healthy ]; do sleep 0.5; done
    echo "  $s healthy after $(echo "$(now) - $1" | awk '{printf "%.0f", $1-$3}') s"
  done
  $dc logs keycloak | grep -o 'started in [0-9.]*s' | tail -1 | sed 's/^/  keycloak log: /'
}
mem() {
  docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' $(for s in $svcs; do echo hr-kc-proof-$s-1; done) |
    awk '{v=$2; if (v ~ /GiB/) m=v*1024; else if (v ~ /MiB/) m=v+0; else m=v/1024; t+=m; sub(/hr-kc-proof-/,"",$1); printf "  %-12s %6.0f MiB\n",$1,m} END {printf "  %-12s %6.0f MiB\n","total",t}'
}
peak() {
  for s in $svcs; do
    docker exec "hr-kc-proof-$s-1" sh -c 'printf "%s %s %s\n" $(cat /sys/fs/cgroup/memory.peak) $(grep -w anon /sys/fs/cgroup/memory.stat | cut -d" " -f2) $(grep -w oom_kill /sys/fs/cgroup/memory.events | cut -d" " -f2)' |
      awk -v s=$s '{printf "  %-10s peak incl. page cache %5.0f MiB, anon now %5.0f MiB, oom kills %s\n",s,$1/1048576,$2/1048576,$3}'
  done
}

$dc --profile rewrite down -v >/dev/null 2>&1
echo "== first start (empty volume, images built), CPUs: ${CPUSET-0,1}"
t=$(now); $dc up -d $svcs >/dev/null 2>&1; ready "$t"
echo "== second start (existing data)"
$dc stop >/dev/null 2>&1
t=$(now); $dc up -d $svcs >/dev/null 2>&1; ready "$t"
$dc up -d client-a >/dev/null 2>&1
$dc exec -T client-a npx tsx proofs/setup.ts
echo "== idle, 2 minutes after start"
sleep 120; mem
$dc exec -T client-a npx tsx proofs/proof2-load.ts 200 import
echo "== burst"
docker stats --format '{{.Name}} {{.MemUsage}} {{.CPUPerc}}' $(for s in $svcs; do echo hr-kc-proof-$s-1; done) > results/stats.txt &
stats=$!
$dc exec -T client-a npx tsx proofs/proof2-load.ts 200
kill $stats 2>/dev/null || true
echo "== highest sample during the burst (docker stats)"
sed 's/\x1b\[[0-9;]*[A-Za-z]//g' results/stats.txt | awk 'NF<2 {next} {v=$2; if (v ~ /GiB/) m=v*1024; else if (v ~ /MiB/) m=v+0; else m=v/1024; if (m>a[$1]) a[$1]=m} END {for (n in a) {t+=a[n]; s=n; sub(/hr-kc-proof-/,"",s); printf "  %-12s %6.0f MiB\n",s,a[n]} printf "  sum of highest %6.0f MiB\n",t}'
echo "== 1 minute after the burst"; sleep 60; mem
echo "== sustained: 4000 sign-ins"
$dc exec -T client-a npx tsx proofs/proof2-load.ts 200 4000; mem
echo "== cgroup counters"; peak
