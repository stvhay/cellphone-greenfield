# syntax=docker/dockerfile:1
# Digest-pinned x86_64 batch physics/routing/emulation image for LAN host `knuth` (ADR 0005).
# Ephemeral CLI execution only: no web UI, no Caddy proxy, no Watchtower auto-restart.

ARG BASE_IMAGE=ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09

# ---- Stage 1: Build headless openEMS + CSXCAD + Python bindings + scikit-rf ----
FROM ${BASE_IMAGE} AS builder-openems
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake git pkg-config ca-certificates \
    libhdf5-dev libvtk9-dev libboost-all-dev libcgal-dev libtinyxml-dev \
    libgmp-dev libmpfr-dev zlib1g-dev \
    python3 python3-dev python3-venv \
    && rm -rf /var/lib/apt/lists/*

ARG OPENEMS_PROJECT_SHA=71dec6f66771743e1a4a432a59838ad2784ba504
WORKDIR /src
RUN git clone https://github.com/thliebig/openEMS-Project.git \
    && cd openEMS-Project \
    && git checkout "${OPENEMS_PROJECT_SHA}" \
    && git submodule update --init --recursive --depth 1

# Build headless C++ toolchain (fparser, CSXCAD, openEMS, nf2ff) — skip AppCSXCAD GUI.
RUN cd /src/openEMS-Project \
    && ./update_openEMS.sh /opt/openems --disable-GUI --skip-dep-check --njobs="$(nproc)"

# Build Python virtualenv with CSXCAD, openEMS, and scikit-rf bindings.
ENV CSXCAD_INSTALL_PATH=/opt/openems \
    OPENEMS_INSTALL_PATH=/opt/openems \
    LD_LIBRARY_PATH=/opt/openems/lib
RUN python3 -m venv /opt/solvers-venv \
    && /opt/solvers-venv/bin/pip install --no-cache-dir --upgrade pip setuptools wheel \
    && /opt/solvers-venv/bin/pip install --no-cache-dir \
       numpy scipy matplotlib h5py scikit-rf cython \
    && /opt/solvers-venv/bin/pip install --no-build-isolation --no-cache-dir \
       /src/openEMS-Project/CSXCAD/python \
    && /opt/solvers-venv/bin/pip install --no-build-isolation --no-cache-dir \
       /src/openEMS-Project/openEMS/python

# ---- Stage 2: Build headless ElmerSolver + ElmerGrid ----
FROM ${BASE_IMAGE} AS builder-elmer
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gfortran cmake git pkg-config ca-certificates \
    libopenmpi-dev libblas-dev liblapack-dev libscalapack-openmpi-dev \
    && rm -rf /var/lib/apt/lists/*

ARG ELMER_TAG=release-26.2
WORKDIR /src
RUN git clone --depth 1 --branch "${ELMER_TAG}" https://github.com/ElmerCSC/elmerfem.git elmerfem \
    && cmake -S elmerfem -B elmer-build \
       -DCMAKE_BUILD_TYPE=Release \
       -DCMAKE_INSTALL_PREFIX=/opt/elmer \
       -DWITH_ELMERGUI=OFF \
       -DWITH_MPI=ON \
       -DWITH_OpenMP=ON \
       -DWITH_Mumps=OFF \
       -DWITH_Hypre=OFF \
       -DWITH_Trilinos=OFF \
    && cmake --build elmer-build -j"$(nproc)" \
    && cmake --install elmer-build

# ---- Stage 3: Lean runtime image ----
FROM ${BASE_IMAGE} AS runtime
LABEL com.centurylinklabs.watchtower.enable="false" \
      org.opencontainers.image.title="cellphone-solvers" \
      org.opencontainers.image.version="0.1.0" \
      org.opencontainers.image.description="Headless x86_64 solver bundle for cellphone-greenfield (ADR 0005)"

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl tar gzip xz-utils \
    python3 python3-venv \
    calculix-ccx ngspice gmsh device-tree-compiler qemu-system-arm openmpi-bin \
    libgomp1 libgfortran5 libblas3 liblapack3 \
    libhdf5-103-1t64 libhdf5-hl-100t64 libtinyxml2.6.2v5 libvtk9.1t64 \
    libboost-thread1.83.0 libboost-date-time1.83.0 \
    libboost-serialization1.83.0 libboost-filesystem1.83.0 \
    libboost-system1.83.0 libboost-chrono1.83.0t64 \
    libboost-program-options1.83.0 \
    libopenmpi3t64 libscalapack-openmpi2.2 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder-openems /opt/openems /opt/openems
COPY --from=builder-openems /opt/solvers-venv /opt/solvers-venv
COPY --from=builder-elmer /opt/elmer /opt/elmer

# Shared library paths for openEMS/CSXCAD/Elmer.
RUN printf '/opt/openems/lib\n/opt/elmer/lib\n/opt/elmer/lib/elmersolver\n' \
    > /etc/ld.so.conf.d/cellphone-solvers.conf \
    && ldconfig

# Pinned Renode v1.17.1 portable linux-x64.
ARG RENODE_VERSION=1.17.1
RUN mkdir -p /opt/renode \
    && curl -fsSL "https://github.com/renode/renode/releases/download/v${RENODE_VERSION}/renode-${RENODE_VERSION}.linux-portable.tar.gz" \
       -o /tmp/renode.tar.gz \
    && tar -xzf /tmp/renode.tar.gz --strip-components=1 -C /opt/renode \
    && rm /tmp/renode.tar.gz \
    && ln -s /opt/renode/renode /usr/local/bin/renode

# Pinned Freerouting CLI v2.6.0 linux-x64 with verified SHA-256.
ARG FREEROUTING_VERSION=2.6.0
ARG FREEROUTING_SHA256=dafccebde17577c6752e755eaba40504a6b37df03842b57be8b1bc9d17132445
RUN mkdir -p /opt/freerouting \
    && curl -fsSL "https://github.com/freerouting/freerouting/releases/download/v${FREEROUTING_VERSION}/freerouting-cli-${FREEROUTING_VERSION}-linux-x64.tar.gz" \
       -o /tmp/freerouting-cli.tar.gz \
    && echo "${FREEROUTING_SHA256}  /tmp/freerouting-cli.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/freerouting-cli.tar.gz -C /opt/freerouting \
    && rm /tmp/freerouting-cli.tar.gz \
    && FR_BIN="$(find /opt/freerouting -maxdepth 3 -type f -name 'freerouting-cli' | head -n 1)" \
    && test -n "${FR_BIN}" \
    && chmod +x "${FR_BIN}" \
    && ln -s "${FR_BIN}" /usr/local/bin/freerouting-cli

COPY smoke_test.sh /usr/local/bin/smoke_test.sh
RUN chmod +x /usr/local/bin/smoke_test.sh

ENV PATH="/opt/solvers-venv/bin:/opt/openems/bin:/opt/elmer/bin:/opt/renode:/usr/local/bin:${PATH}" \
    CSXCAD_INSTALL_PATH="/opt/openems" \
    OPENEMS_INSTALL_PATH="/opt/openems" \
    ELMER_HOME="/opt/elmer" \
    OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1

WORKDIR /work
CMD ["/usr/local/bin/smoke_test.sh"]
