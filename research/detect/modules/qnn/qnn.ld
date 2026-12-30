/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* One flat position-independent blob; the card build puts bench_load (.text.entry) at offset 0. */
SECTIONS
{
  . = 0;
  .text : {
    KEEP(*(.text.entry))
    KEEP(*(.text .text.*))
    *(.rodata .rodata.*)
    . = ALIGN(8);
  }
  .data : { *(.data .data.* .bss .bss.* COMMON) }
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) *(.note*) }
}
