/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Network priority (2026-11-29, docs/firmware-research-2026-11-28.md "network priority, v96").
 *
 * Built into the EG and run in place (features/connect/net_priority.py): no writable data.
 * The camera's kernel is T-Kernel (svc #6 system calls, svc #9 debugger support; function
 * codes as T-Kernel 2.0). The network / PTP-IP tasks are created at boot (QEMU: PTPSIC is
 * task 0x0100004C before the live view), so the task table cannot be changed afterwards;
 * instead np_apply walks the task IDs (0x01000000 | 1..NMAX), reads each task's name with
 * td_ref_dsname(TN_TSK, tid, name) and sets the wanted base priority of the network tasks
 * with tk_chg_pri(tid, pri). QEMU: tk_chg_pri(0x0100004C, 26) -> E_OK and td_ref_tsk then
 * reports priority 26.
 *
 * Entry (Thumb, at offset 0): np_apply(level): 0 stock, 1 high (26..30, the v58 test build),
 * 2 aggressive (one step above: 25..29, still below every live-view, AF, detection and
 * recording task, all <= 24). Returns the number of tasks changed.
 */
#include <stdint.h>

#define TK_CHG_PRI ((int32_t (*)(int32_t, int32_t))0x10035E48u)        /* ARM stub, svc #6 0x80090200 */
#define TD_REF_DSNAME ((int32_t (*)(uint32_t, int32_t, char *))0x10035D3Du)   /* Thumb veneer (bx pc) to the ARM stub, svc #9 0x802E0300; stock 0x1005AF8E branches here */
#define TN_TSK 1u
#define TID_BASE 0x01000000
#define NMAX 512

struct net { char name[8]; uint8_t pri[3]; uint8_t pad; };
static const struct net NET[] = {
    { "PTPSIC",   { 32, 26, 25 }, 0 }, { "PTPPOS",   { 32, 26, 25 }, 0 }, { "PTPPIP",   { 32, 26, 25 }, 0 },
    { "PTPCMAIN", { 32, 26, 25 }, 0 }, { "WDCWIFI",  { 32, 26, 25 }, 0 }, { "PCW_SEND", { 30, 26, 25 }, 0 },
    { "PTPCBRG",  { 34, 28, 27 }, 0 }, { "PTPCMSG",  { 34, 28, 27 }, 0 }, { "NETAMAIN", { 34, 28, 27 }, 0 },
    { "LSWIFI",   { 34, 28, 27 }, 0 }, { "LSPTP",    { 34, 28, 27 }, 0 }, { "LSMAIN",   { 34, 28, 27 }, 0 },
    { "PCW_MAIN", { 34, 28, 27 }, 0 }, { "PCW_EVT",  { 34, 28, 27 }, 0 }, { "PTPCCYC",  { 36, 30, 29 }, 0 },
};

static int same(const char *a, const char *b)
{
    for (int i = 0; i < 8; i++) { if (a[i] != b[i]) return 0; if (!a[i]) return 1; }
    return 1;
}

__attribute__((used)) uint32_t np_apply(uint32_t level)
{
    if (level > 2u) level = 0;
    uint32_t changed = 0;
    for (int32_t n = 1; n <= NMAX; n++) {
        char name[12];
        for (int i = 0; i < 12; i++) name[i] = 0;
        if (TD_REF_DSNAME(TN_TSK, TID_BASE | n, name) != 0) continue;
        for (uint32_t k = 0; k < sizeof(NET) / sizeof(NET[0]); k++)
            if (same(name, NET[k].name)) {
                if (TK_CHG_PRI(TID_BASE | n, NET[k].pri[level]) == 0) changed++;
                break;
            }
    }
    return changed;
}

__attribute__((naked, used, section(".text.entry"))) void np_entries(void)
{
    __asm__ volatile("b.w np_apply\n");
}
