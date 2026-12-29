# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# Shared by live AF and both replay targets. 'legacy' preserves caller flags.
case "${WL_QNN_PROFILE:-legacy}" in
    legacy) ;;
    unroll) flags="$flags -DQNN_UNROLL -DQNN_FIRST_PAIR" ;;
    packed) flags="$flags -DQNN_UNROLL -DQNN_FIRST_PAIR -DQNN_FIXED_PACK" ;;
    pipe) flags="$flags -DQNN_UNROLL -DQNN_FIRST_PAIR -DQNN_FIXED_PACK -DQNN_PIPE" ;;
    *) echo "Unknown WL_QNN_PROFILE: $WL_QNN_PROFILE" >&2; exit 2 ;;
esac
