#!/usr/bin/env bash
# Download and verify the pinned dependency archives for provision-stack.sh.
set -euo pipefail
cd "$(dirname "$0")/deps-era"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
dl() {
  local name=$1 url=$2
  if [ -f "$name" ] && awk -v name="$name" '$2 == name' SHA256SUMS | shasum -a 256 -c - >/dev/null; then
    return
  fi
  curl -fLsS --retry 2 --max-time 300 "$url" -o "$work/$name"
  awk -v name="$name" '$2 == name' SHA256SUMS |
    (cd "$work" && shasum -a 256 -c -)
  mv "$work/$name" "$name"
}

dl mongodb-2.6.12.tgz https://fastdl.mongodb.org/linux/mongodb-linux-x86_64-2.6.12.tgz

# Pin the upstream source by Git object ID, then checksum the local archive.
sflow_commit=2a9ccdbcbd12647a29c908481d8e598da36d48d1
sflow_archive=sflowtool-3.36-2015.tar.gz
if ! shasum -a 256 -c sflowtool.sha256 >/dev/null 2>&1; then
  git init -q "$work/sflowtool"
  git -C "$work/sflowtool" -c fetch.fsckObjects=true fetch -q --depth=1 \
    https://github.com/sflow/sflowtool.git "$sflow_commit"
  test "$(git -C "$work/sflowtool" rev-parse FETCH_HEAD)" = "$sflow_commit"
  git -C "$work/sflowtool" archive --format=tar --prefix=sflowtool-3.36-2015/ \
    "$sflow_commit" | gzip -n > "$work/$sflow_archive"
  (cd "$work" && shasum -a 256 "$sflow_archive" > sflowtool.sha256)
  mv "$work/$sflow_archive" "$work/sflowtool.sha256" .
fi
# mininet 2.2.1
dl mininet-2.2.1.tar.gz https://codeload.github.com/mininet/mininet/tar.gz/refs/tags/2.2.1
# ryu 3.26 + era python deps (sdists)
dl ryu-3.26.tar.gz https://files.pythonhosted.org/packages/44/3b/f8092902a460a61b498f4098d75edda9cc2a4ccf1124d7dfb34a4addc6c4/ryu-3.26.tar.gz
dl networkx-1.8.1.tar.gz https://files.pythonhosted.org/packages/1e/ce/c5f0d432ab38b114a18020c1f716e08347b580b6865111ef1314995627a2/networkx-1.8.1.tar.gz
dl decorator-3.4.0.tar.gz https://files.pythonhosted.org/packages/f3/26/876d492f2394f29401eb652ddfa53dec2bc8721861c7fe0dce1b5d0d2b6a/decorator-3.4.0.tar.gz
dl six-1.10.0.tar.gz https://files.pythonhosted.org/packages/source/s/six/six-1.10.0.tar.gz
dl pbr-1.3.0.tar.gz https://files.pythonhosted.org/packages/source/p/pbr/pbr-1.3.0.tar.gz
dl greenlet-0.4.9.tar.gz https://files.pythonhosted.org/packages/source/g/greenlet/greenlet-0.4.9.tar.gz
dl msgpack-python-0.4.6.tar.gz https://files.pythonhosted.org/packages/source/m/msgpack-python/msgpack-python-0.4.6.tar.gz
dl netaddr-0.7.18.tar.gz https://files.pythonhosted.org/packages/source/n/netaddr/netaddr-0.7.18.tar.gz
dl repoze.lru-0.6.tar.gz https://files.pythonhosted.org/packages/source/r/repoze.lru/repoze.lru-0.6.tar.gz
dl Routes-2.2.tar.gz https://files.pythonhosted.org/packages/source/R/Routes/Routes-2.2.tar.gz
dl WebOb-1.4.2.tar.gz https://files.pythonhosted.org/packages/source/W/WebOb/WebOb-1.4.2.tar.gz
dl stevedore-1.7.0.tar.gz https://files.pythonhosted.org/packages/source/s/stevedore/stevedore-1.7.0.tar.gz
dl eventlet-0.17.4.tar.gz https://files.pythonhosted.org/packages/source/e/eventlet/eventlet-0.17.4.tar.gz
dl oslo.config-1.15.0.tar.gz https://files.pythonhosted.org/packages/source/o/oslo.config/oslo.config-1.15.0.tar.gz
dl pymongo-2.8.tar.gz https://files.pythonhosted.org/packages/source/p/pymongo/pymongo-2.8.tar.gz

shasum -a 256 -c SHA256SUMS sflowtool.sha256
