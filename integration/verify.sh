#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
wheel=$(realpath "${1:?local wheel required}")
test -f "$wheel"
scripts=$PWD/integration
image=sha256:3585021bc37f2a6dd4247c7501c918cf5d760f4e20aaded6cbdc02730369e115
dir=$(mktemp -d)
cd "$dir"
mkdir -p lab/books lab/extra
id=$(sudo -n docker run --pull never -d --network none --memory 1500m --cpus 2 \
 --tmpfs /config:rw,exec,size=300m -v "$dir/lab/books:/books:ro" -v "$dir/lab/extra:/extra:ro" "$image")
cleanup_lab() {
 sudo -n docker rm -fv "$id" >/dev/null
 python3 -c 'import os, shutil, sys; assert os.getcwd()==sys.argv[1]; shutil.rmtree(sys.argv[1])' "$dir"
}
trap cleanup_lab EXIT
test "$(sudo -n docker inspect "$id" -f '{{.HostConfig.NetworkMode}}')" = none
pid=$(sudo -n docker inspect "$id" -f '{{.State.Pid}}')
lab_exec() {
 sudo -n nsenter -t "$pid" -n -- setpriv --reuid="$(id -u)" --regid="$(id -g)" --clear-groups \
 env -i KTRS_ISOLATED_FIXTURE=1 PATH=/usr/bin:/bin PYTHONPATH="$wheel" "$@"
}
for n in {1..60}; do
 if lab_exec curl -fs http://127.0.0.1:25600/api/v1/claim >/dev/null; then break; fi
 sleep 1
done
sudo -n docker logs "$id" 2>&1 | grep '^Version:'
lab_exec python3 -B "$scripts/setup_lab.py"
if [[ "${2:-}" = discovery ]]; then
 lab_exec python3 -B "$scripts/discovery_run.py"
else
 lab_exec python3 -B "$scripts/run.py"
fi
