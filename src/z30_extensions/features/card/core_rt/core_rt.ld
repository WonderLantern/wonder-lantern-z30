/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Core runtime (C part of WL.PATCH): linked at the tail address Core allocated for it.
 * .bss is folded into .data so the flat image carries its zero-initialised storage. */
PROVIDE(_rt_base = 0x20000000);
SECTIONS
{
    . = _rt_base;
    .text : ALIGN(8) {
        *(.text .text.*)
        *(.rodata .rodata.*)
        . = ALIGN(4);
    }
    .data : ALIGN(4) {
        *(.data .data.*)
        *(.bss .bss.* COMMON)
        . = ALIGN(4);
    }
    /DISCARD/ : {
        *(.ARM.exidx* .ARM.extab* .comment .note* .eh_frame* .ARM.attributes)
    }
}
