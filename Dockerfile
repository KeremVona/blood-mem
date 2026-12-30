# The pinned toolchain: everything that builds, tests or measures blood-mem runs in this image.
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates clang curl git lld llvm python3 sqlite3 && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:274a4dcb8b763c0f565110f77aa764f26b1d46dd071cbed569ecf195ede8adb3 https://raw.githubusercontent.com/anomalyco/blood/v0.0.26/tools/install/install.sh /tmp/install.sh
RUN sh /tmp/install.sh --version 0.0.26
ENV PATH=/root/.blood/bin:$PATH
WORKDIR /work
