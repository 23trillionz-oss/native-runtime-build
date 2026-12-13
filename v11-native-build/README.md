# Native CPython and SQLite build recipe — V15

This repository contains a manual-only build recipe for CPython 3.14.7 and SQLite 3.53.4 on x86_64 Ubuntu 24.04. It contains generic build scripts, public source/dependency references, and a pinned test-only wheelhouse. It contains no application source, credentials, market data, private evidence, or runtime deployment configuration.

The workflow is restricted to a public repository, uses a digest-pinned Ubuntu container and immutable action revisions, and uploads a one-day build artifact. Standard public-repository runner execution is documented as free, but artifact storage and account-level billing state are separate. A repository owner must verify available included storage and account spending settings before dispatch; the workflow input is an owner attestation and does not itself verify account billing.

The workflow is manual-only (`workflow_dispatch`). It does not deploy software or connect to any data provider. The output is a generic runtime build artifact, not an application runner or production release. The pre-install gate rejects an empty or incomplete build script. A separate mandatory post-build step reopens and verifies the packaged archive and its internal manifest, safely extracts the runtime, runs the extracted Python/SQLite behavior checks, revalidates locked wheels and dependency imports, and checks that receipts bind the archive and smoke results. A zero-exit no-op cannot pass this functional gate.

The included userspace resource monitor samples filesystem allocation, terminates on observed budget violations, and fails if a sampling gap exceeds 500 ms. It is not a kernel quota and cannot prove that transient peaks between samples never exceeded a limit. The final report states this limitation and its accounting scope.


V15R3 correction: the inner runtime SHA256SUMS is bounded at 4 MiB, rather than 64 KiB. The original bound was smaller than the manifest required by the installed CPython standard library alone. The separate outer output-manifest limit remains 64 KiB. Archive-size, unpacked-size, exact inventory, per-file digest, smoke and resource-accounting checks are unchanged. This correction passed source-derived manifest regression, not a native Ubuntu build; independent successor review and actual native execution remain required.
