/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
ENTRY(awdl_radio_start)
PHDRS {
    program PT_LOAD FLAGS(5);
    mailbox PT_LOAD FLAGS(6);
}
SECTIONS {
    . = 0;
    .text : { *(.text*) *(.rodata*) } :program
    .data : { *(.data*) *(.got*) }
    ASSERT(SIZEOF(.text) <= 2048, "RX program full")
    ASSERT(SIZEOF(.data) == 0, "RX must be position independent")
    .bss 2048 (NOLOAD) : { *(.bss*) } :mailbox
    ASSERT(SIZEOF(.bss) == expected_box, "RX mailbox layout")
}
