/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Linker script for Wonder Lantern Z30 C Mods (.PAT tail).
 *
 * tools/build_mod.py links the same object files at three 64 KiB-aligned bases
 * via --defsym=_wl_base=0x... so card.find_relocs() can extract ABS32 / MOVT
 * relocations and verify them against the third link.
 *
 * .text.wl_entry is pinned at offset 0 so the INIT section entry is always 0.
 * .bss is folded into .data (PROGBITS) so the flat binary includes zero-filled
 * static storage inside the allocated TAIL without a separate BSS allocator.
 */

PROVIDE(_wl_base = 0x20000000);

ENTRY(_wl_mod_entry)

SECTIONS
{
    . = _wl_base;

    .text : ALIGN(4) {
        KEEP(*(.text.wl_entry))
        *(.text .text.*)
        *(.rodata .rodata.*)
        . = ALIGN(4);
    }

    .wl_meta : ALIGN(4) {
        KEEP(*(.wl_meta))
        . = ALIGN(4);
    }

    /* WL_HOOK declarations (Core API v7); tools/build_mod.py fills each replay. */
    .wl_hooks : ALIGN(4) {
        KEEP(*(.wl_hooks))
        . = ALIGN(4);
    }

    .data : ALIGN(4) {
        *(.data .data.*)
        *(.bss .bss.* COMMON)
        . = ALIGN(4);
        /* The loader reads exactly the file into the mod's block and has no bss step:
         * this word makes .data PROGBITS, so the zeros of .bss are part of the file. */
        LONG(0)
    }

    /* Named hook sites and imports (WL_MOD_SITE_*, WL_IMPORT): stay in TAIL, the entry
     * stub resolves them through Core's "wl.stock" service before wl_mod_init(). */
    .wl_sites : ALIGN(4) {
        __wl_sites_start = .;
        KEEP(*(.wl_sites))
        __wl_sites_end = .;
    }

    .wl_imports : ALIGN(4) {
        __wl_imports_start = .;
        KEEP(*(.wl_imports))
        __wl_imports_end = .;
    }

    /* Declarative static edit specs; extracted by tools/build_mod.py and stripped from TAIL. */
    .wl_edits : ALIGN(4) {
        KEEP(*(.wl_edits))
        . = ALIGN(4);
    }

    /DISCARD/ : {
        *(.ARM.exidx* .ARM.extab* .comment .note* .eh_frame*)
    }
}
