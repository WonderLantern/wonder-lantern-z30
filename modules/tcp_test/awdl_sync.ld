/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
ENTRY(sync_summary)
SECTIONS {
    .control 0x203b8 : { *(.control) }
    .format 0x1a3770 : { *(.format) *(.classify) *(.rodata*) }
    .entry 0x1aef26 : { *(.entry) }
    .receive 0x1aef5a : { *(.receive) }
    .text 0x1ed1ec : { *(.text*) }
    .other : { *(.bss*) *(.data*) *(.got*) }
    ASSERT(SIZEOF(.other) == 0, "No external chip state")
    ASSERT(SIZEOF(.entry) == 16, "Unexpected entry")
    ASSERT(SIZEOF(.text) <= 112, "Counter text too large")
    ASSERT(SIZEOF(.format) <= 768, "Classifier exceeds reserved formatter")
}
