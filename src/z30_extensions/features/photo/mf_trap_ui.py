# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
# Earlier MIT contributions retain their terms (licenses/Wonder-Lantern-Z30-MIT.txt).
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""One-shot Photo picker. Neither the mode nor its last outcome is persisted."""

import struct

from ...assembly import constant as c, invoke as n
from ..menu.page import ListPage, Pick, Row, own_slots
from . import mf_trap
from .mf_trap import TRIPLET_STATUS

PAGE_INDEX = 1000
TITLE = ('Trap once', ('陷阱对焦一次', '陷阱對焦一次'))
OPTIONS = ('OFF', ('1 frame', ('1 张', '1 張')), ('3 buffered', ('预拍 3 张', '預拍 3 張')))
# Keep the side effects visible before opening the mode picker.
PAGE = ListPage(
    'mftrap',
    PAGE_INDEX,
    TITLE,
    [
        Pick(TITLE, OPTIONS),
        Row(('Enabling turns off', ('开启后将关闭', '開啟後將關閉'))),
        Row(('Pre-capture and', ('预拍摄和实况照片', '預拍攝和實況照片'))),
        Row(('Live Photo until', ('拍摄结束后', '拍攝結束後'))),
        Row(('manually restored', ('需手动重新开启', '需手動重新開啟'))),
    ],
    slots=own_slots('mftrap'),
)


def prepare(plan, f, resources, allocation_size):
    t = plan.trap_state
    status = [
        ('OFF', '关闭', '關閉'),
        ('Start failed', '启动失败', '啟動失敗'),
        ('Armed', '等待半按', '等待半按'),
        ('No trigger', '未触发', '未觸發'),
        ('Conflict', '功能冲突', '功能衝突'),
        ('Busy', '相机忙', '相機忙'),
        ('Settings', '检查设置', '檢查設定'),
        ('Expired', '合焦失效', '合焦失效'),
        ('Refused', '请求被拒', '請求被拒'),
        ('Submitted', '已提交', '已提交'),
        ('Timed out', '超时', '逾時'),
        *TRIPLET_STATUS,
    ]
    labels = plan.alloc(struct.pack(f'<{len(status)}I', *(resources.alloc(en, (cn, tw)) for en, cn, tw in status)))
    # The picker always highlights OFF after the shot. The category keeps
    # the diagnostic on the right until the next explicit user choice.
    modes = plan.alloc(struct.pack('<3I', 0, *(resources.alloc(*item) for item in OPTIONS[1:])))
    summary = f"""cmp r4,#0;beq outcome;{c('r0', modes)}ldr r0,[r0,r4,lsl #2];b value;
        outcome:{c('r1', t)}ldr r1,[r1,#28];cmp r1,#{len(status) - 1};
        it hi;movhi r1,#0;{c('r0', labels)}ldr r0,[r0,r1,lsl #2];value:"""
    load = c('r0', t) + 'ldr r1,[r0];cmp r1,#0;it ne;ldrne r1,[r0,#124];cmp r1,#2;it hi;movhi r1,#0;'
    return PAGE.prepare(
        plan,
        f,
        resources,
        allocation_size,
        summary=summary,
        rows={0: dict(load=load, store='mov r0,r4;' + n(plan.trap_arm) + 'b done;')},
    )


def finish(plan, f, extension, identifiers):
    mf_trap.install(plan, f)
    plan.features['mf_trap_control'] = PAGE.finish(plan, f, extension, identifiers)
