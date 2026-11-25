#!/bin/bash
# provision-stack.sh — installs the SDEFIX-era (2015) stack inside the
# container (Debian 8 jessie, created by create-lxc.sh).
# Expects the dependency archives and checksums in /opt/sdefix-repro/packages.
# See the preparation steps in RUNBOOK.md.
set -euo pipefail
export LC_ALL=C LANG=C
PKG=/opt/sdefix-repro/packages
B=/tmp/sdefix-build
rm -rf $B && mkdir -p $B

echo "== verify dependency archives =="
(cd "$PKG" && sha256sum -c SHA256SUMS sflowtool.sha256)

# --- era apt packages (jessie archive; see create-lxc.sh for sources.list) ---
apt-get -y --force-yes -o Acquire::Check-Valid-Until=false install \
  openvswitch-switch iperf python python-pip python-dev gcc make \
  libc6-dev tcpdump curl git unzip help2man telnet \
  autoconf automake libtool

install_sdist() {  # install_sdist <tarball> [vars...]
  local t="$1"; shift
  local d=$(basename "$t" .tar.gz)
  rm -rf "$B/$d"
  tar xzf "$PKG/$t" -C "$B"
  cd "$B/$d"
  env "$@" python setup.py -q install
  cd /
  echo "OK: $d"
}

# --- pure/C era Python dependencies (order: base first) ---
install_sdist six-1.10.0.tar.gz
install_sdist pbr-1.3.0.tar.gz PBR_VERSION=1.3.0
install_sdist greenlet-0.4.9.tar.gz
install_sdist msgpack-python-0.4.6.tar.gz
install_sdist netaddr-0.7.18.tar.gz
install_sdist repoze.lru-0.6.tar.gz
install_sdist Routes-2.2.tar.gz
install_sdist WebOb-1.4.2.tar.gz
install_sdist stevedore-1.7.0.tar.gz PBR_VERSION=1.7.0
install_sdist eventlet-0.17.4.tar.gz
install_sdist decorator-3.4.0.tar.gz
install_sdist networkx-1.8.1.tar.gz

# --- oslo.config 1.15 (PEP 508 marker patch on tests_require; build-only) ---
rm -rf $B/oslo.config-1.15.0
tar xzf $PKG/oslo.config-1.15.0.tar.gz -C $B
cd $B/oslo.config-1.15.0
sed -i "s/;python_version!='2\.6'//" setup.py
PBR_VERSION=1.15.0 python setup.py -q install
cd /
echo "OK: oslo.config-1.15.0 (patched tests_require)"

# --- Ryu 3.26 ---
install_sdist ryu-3.26.tar.gz PBR_VERSION=3.26

# --- pymongo 2.8 ---
install_sdist pymongo-2.8.tar.gz

# --- MongoDB 2.6.12 (era binary; glibc 2.19 compatible; needs LC_ALL set) ---
mkdir -p /opt/mongodb
tar xzf $PKG/mongodb-2.6.12.tgz -C /opt/mongodb --strip-components=1
ln -sf /opt/mongodb/bin/mongod /opt/mongodb/bin/mongo \
       /opt/mongodb/bin/mongodump /usr/local/bin/
echo "OK: mongodb-2.6.12 (remember: export LC_ALL=C before running mongod)"

# --- sflowtool 3.36 (2015 GitHub import; autotools; era autoconf works) ---
rm -rf $B/sflowtool
tar xzf $PKG/sflowtool-3.36-2015.tar.gz -C $B
cd $B/sflowtool-*
# autoreconf can fail on the first automake pass with era versions;
# the individual commands below are the validated sequence
autoreconf -fi || true
automake --add-missing --foreign || true
autoreconf -fi || true
./configure
make
cp src/sflowtool /usr/local/bin/
cd /
echo "OK: sflowtool-3.36"

# --- Mininet 2.2.1 (core: python module + mn; OVS userspace from apt) ---
rm -rf $B/mininet-2.2.1
tar xzf $PKG/mininet-2.2.1.tar.gz -C $B
cd $B/mininet-2.2.1
make install MININET_PREFIX=/usr > /dev/null
cd /
echo "OK: mininet-2.2.1"

# --- verification (a fresh provision must pass every line) ---
echo "== VERIFICATION =="
export PATH=/usr/local/bin:$PATH
python - <<'PY'
import ryu, eventlet, msgpack, netaddr, oslo.config, routes, webob, networkx, six
print("python deps OK")
PY
ryu-manager --version
mn --version
mongod --version
command -v sflowtool
command -v iperf
ovs-vsctl --version
python -c "import pymongo; print('pymongo', pymongo.version)"
echo "PROVISION-OK"
