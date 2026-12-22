# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Live Photo page on the menu's video slot: Off / Test P3 only / Live Photo, plus a status row.

The choice is volatile: the camera always starts with it off (docs/live-photo.md).
"""
import struct
from ...assembly import assemble, constant as c, invoke
from ..menu.slots import page_slots

PAGE_INDEX = 960
TITLE_SLOT, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('video', 3)
CHOICES = ('Off', 'Test only', 'Live Photo')
# lp_status(): 0..3, then enum result of live_photo.c from R_SAVED on.
STATUS = ('Off', 'Armed', 'Working', 'Fault - restart', 'Saved', 'Test OK', 'No frames', 'Not ready',
          'Low memory', 'P3 refused', 'Encoder error', 'Too short', 'No JPEG', 'Clip error', 'Write error')
CHINESE = {
    'Live Photo': ('实况照片', '實況照片'), 'Test only': ('仅测试', '僅測試'), 'Armed': ('待命', '待命'),
    'Working': ('处理中', '處理中'), 'Fault - restart': ('异常，请重启相机', '異常，請重啟相機'),
    'Test OK': ('测试通过', '測試通過'), 'No frames': ('没有画面', '沒有畫面'), 'Not ready': ('未就绪', '未就緒'),
    'Low memory': ('内存不足', '記憶體不足'), 'P3 refused': ('无法切换', '無法切換'),
    'Encoder error': ('编码错误', '編碼錯誤'), 'Too short': ('时间太短', '時間太短'),
    'No JPEG': ('没有 JPEG', '沒有 JPEG'), 'Clip error': ('视频错误', '視訊錯誤'), 'Write error': ('写入失败', '寫入失敗'),
}
SIZES = dict(bitrate_labels=512, bitrate_open=160, bitrate_action=160, bitrate_restore=8)


def prepare(plan, f, resources, allocation_size):
    p = plan.features['live_photo']
    state, api = p['state'], p['functions']
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    title = resources.alloc('Live Photo', CHINESE['Live Photo'])
    labels = plan.alloc(struct.pack('<3I', *(resources.alloc(s, CHINESE.get(s)) for s in CHOICES)))
    statuses = plan.alloc(struct.pack(f'<{len(STATUS)}I', *(resources.alloc(s, CHINESE.get(s)) for s in STATUS)))
    empty = resources.alloc('')
    rate = plan.alloc(b'00.0 fps\0')
    text = invoke(f['text'])
    codes = dict(bitrate_restore='movs r0,#0;bx lr;')
    codes['bitrate_labels'] = f'''
        push {{r4-r6,lr}};
        {c('r0', title)}movs r1,#{TITLE_SLOT};movs r2,#0;{text}
        {c('r0', title)}movs r1,#{ROOT_SLOT};movs r2,#0;{text}
        movs r5,#0;
      rows:
        {c('r0', labels)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{text}
        {c('r0', empty)}add r1,r5,#{MARK_SLOT};movs r2,#0;{text}
        adds r5,#1;cmp r5,#3;blo rows;
        {c('r0', state)}{invoke(api['lp_status'])}
        {c('r1', statuses)}ldr r0,[r1,r0,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{text}
        {c('r0', state)}{invoke(api['lp_mode'])}mov r4,r0;cmp r4,#0;beq done;
        {c('r0', state)}{invoke(api['lp_rate'])}cmp r0,#0;beq done;
        movw r1,#999;cmp r0,r1;it hi;movhi r0,r1;
        {c('r1', rate)}movs r2,#48;
      tens:
        cmp r0,#100;blo ones;subs r0,#100;adds r2,#1;b tens;
      ones:
        strb r2,[r1];movs r2,#48;
      digit:
        cmp r0,#10;blo output;subs r0,#10;adds r2,#1;b digit;
      output:
        strb r2,[r1,#1];adds r0,#48;strb r0,[r1,#3];mov r0,r1;
        add r1,r4,#{MARK_SLOT};movs r2,#0;{invoke(f['text_ascii'])}
      done:
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['bitrate_open'] = f'''
        push {{r4,lr}};{invoke(f['ensure'])}cmp r0,#0;beq done;
        {invoke(f['bitrate_labels'])}
        movs r0,#2;movw r1,#{PAGE_INDEX};{invoke(0x1045F732)}
        {invoke(f['get'])}{c('r1', allocation_size)}add r0,r0,r1;
        PAGE_IDS;ldr r1,[r1];{invoke(0x1045D54C)}
      done:
        movs r0,#0;pop {{r4,pc}};'''
    codes['bitrate_action'] = f'''
        push {{r4,lr}};ldrh r1,[r0,#22];ldrh r0,[r0,#24];add r1,r0;
        cmp r1,#2;bhi done;{c('r0', state)}{invoke(api['lp_select'])}
        {invoke(f['bitrate_labels'])}movs r0,#2;movw r1,#955;{invoke(0x1045F732)}
      done:
        movs r0,#0;pop {{r4,pc}};'''
    return dict(page_offset=allocation_size, state_offset=allocation_size + 44,
                allocation_size=allocation_size + 52, default=0, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack('<3I', *identifiers))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source.replace('PAGE_IDS;', c('r1', ids)), f[name], SIZES[name]))
    plan.features['live_photo_menu'] = {k: f[k] for k in SIZES}
