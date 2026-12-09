"""The builder window: picks a version of the firmware code from the repository,
downloads it (through a China Mainland mirror when needed) and builds with it.

The window itself (this package) does not import z30_extensions; every build
runs the chosen version's own z30_extensions in a worker process (worker.py),
so one builder program serves every release."""

# Raised only when the page <-> worker contract changes in a way older builders
# cannot follow; a source tree whose z30_extensions.gui.MIN_BUILDER is higher asks
# the user to download a newer builder.
PROTOCOL = 1
