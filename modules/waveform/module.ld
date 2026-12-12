SECTIONS {
  . = 0;
  .text : {
    *(.text.entry)
    *(.text .text.*)
    *(.rodata .rodata.*)
    . = ALIGN(4);
  }
  /DISCARD/ : { *(.comment) *(.ARM.*) *(.note.*) *(.eh_frame) }
}
