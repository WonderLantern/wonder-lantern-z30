/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
SECTIONS {
  . = 0;
  .text : {
    *(.text.entry)
    *(.text*)
    *(.rodata*)
    . = ALIGN(4);
  }
  /DISCARD/ : {
    *(.ARM.exidx*)
    *(.ARM.extab*)
    *(.comment)
    *(.note*)
  }
}
