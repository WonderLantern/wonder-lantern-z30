/* Car detector kernel: one flat position-independent blob; callers use the ELF symbol offsets. */
ENTRY(cardet_run)
SECTIONS
{
  . = 0;
  .text : {
    *(.text .text.*)
    *(.rodata .rodata.*)
    *(.data .data.*)
    . = ALIGN(8);
    *(.bss .bss.* COMMON)
    . = ALIGN(4);
  }
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) *(.note*) }
}
