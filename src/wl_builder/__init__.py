# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The builder window: picks a version of the firmware code from the repository,
downloads it (through a China Mainland mirror when needed) and builds with it.

The window itself (this package) does not import z30_extensions; every build
runs the chosen version's own z30_extensions in a worker process (worker.py),
so one builder program serves every release."""

# The builder program's own version, released as builder-vX.Y.Z. It is independent of the
# firmware code's vX.Y.Z (the WL.PATCH version): one builder downloads and builds every
# firmware release, so it is bumped only when the builder itself changes. The release
# workflow refuses a builder-v tag that does not match it.
VERSION = '1.0.0'

# Raised only when the page <-> worker contract changes in a way older builders
# cannot follow; a source tree whose z30_extensions.gui.MIN_BUILDER is higher asks
# the user to download a newer builder.
PROTOCOL = 1
