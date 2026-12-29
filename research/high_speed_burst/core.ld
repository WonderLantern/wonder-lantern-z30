/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Flat Thumb image. All references to code/data in the core must be relative. */
PHDRS {
  rom PT_LOAD FLAGS(5);
  ram PT_LOAD FLAGS(6);
}
SECTIONS {
  . = 0;
  .text : { *(.text*) } :rom
  .rodata : { *(.rodata*) } :rom
  .data : { *(.data*) } :ram
  .bss : { *(.bss*) *(COMMON) } :ram
  /DISCARD/ : { *(.comment) *(.ARM.attributes) }
}
