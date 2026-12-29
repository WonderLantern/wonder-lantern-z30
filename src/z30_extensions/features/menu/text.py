# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Owned UI labels using the native Chinese language/font configuration."""
import struct
from ...assembly import assemble, constant, invoke
from . import cjk_fonts
from ...platform.fonts import HANS_FONT, HANT_FONT, missing_glyphs

LANGUAGE_KEY = 0x1400
SIMPLIFIED, TRADITIONAL = 26, 27
# Native Unicode setters use style 120. Its default font 15 lacks CJK;
# choose the stock Hans font 2 / Hant font 0 in the runtime style copy.
# Those fonts cover only stock menu characters; cjk_fonts adds the missing
# label characters and ASCII (see platform/fonts.py), and every label is
# checked against the extended fonts.
UNICODE_STYLE = 120
OUTLINE_STYLE = 101          # centered 36px with 2px black outline (0x000000FF), used by stock strips
UNICODE_OUTLINE_STYLE = 89   # identical centered 36px 2px black outline, dedicated runtime slot for CJK
TRANSLATIONS = {
    'Photo LUT': ('照片 LUT', '照片 LUT'),
    'Load SD LUT': ('加载 SD LUT', '載入 SD LUT'),
    'Use embedded LUT': ('使用内置 LUT', '使用內建 LUT'),
    'Disable and release': ('关闭并释放', '關閉並釋放'),
    'Disabled': ('已关闭', '已關閉'),
    'Embedded LUT': ('内置 LUT', '內建 LUT'),
    'SD LUT ready': ('SD LUT 已就绪', 'SD LUT 已就緒'),
    'Invalid LUT': ('无效的 LUT', '無效的 LUT'),
    'LUT too large': ('LUT 文件过大', 'LUT 檔案過大'),
    'Cleanup pending': ('等待释放资源', '等待釋放資源'),
    'Loaded; cleanup pending': ('已加载，等待释放资源', '已載入，等待釋放資源'),
    'File access failed': ('访问文件失败', '存取檔案失敗'),
    'Wi-Fi buffer': ('Wi-Fi \u53d1\u9001', 'Wi-Fi \u50b3\u9001'),
    '64 KiB (stock)': ('64 KiB (stock)', '64 KiB (stock)'),
    'Photo zebra': ('照片高光显示', '照片高光顯示'),
    'Pattern': ('样式', '樣式'),
    'Pattern 1': ('图案1', '圖案1'),
    'Pattern 2': ('图案2', '圖案2'),
    'Threshold': ('强度', '強度'),
    'Portrait UI': ('竖拍显示', '豎拍顯示'),
    'NEF compression': ('NEF 压缩', 'NEF 壓縮'),
    'Lossless': ('无失真压缩', '無失真壓縮'),
    'Compressed': ('压缩', '壓縮'),
    'Uncompressed': ('未压缩', '未壓縮'),
    'Photo aspect': ('照片画幅', '照片畫幅'),
    'Date stamp': ('日期水印', '日期水印'),
    'Y M D': ('年 月 日', '年 月 日'),
    'Y M D H:M': ('年 月 日 时:分', '年 月 日 時:分'),
    'M D Y': ('月 日 年', '月 日 年'),
    'D M Y': ('日 月 年', '日 月 年'),
    'D H:M': ('日 时:分', '日 時:分'),
    'YYYY-MM-DD': ('YYYY-MM-DD', 'YYYY-MM-DD'),
    'Color': ('颜色', '色彩'),
    'Orange': ('橙色', '橙色'),
    'Red': ('红色', '紅色'),
    'Yellow': ('黄色', '黃色'),
    'White': ('白色', '白色'),
    'Glow': ('光晕', '光暈'),
    'Style': ('风格', '風格'),
    'Strength': ('强度', '強度'),
    'LUT strength': ('LUT 强度', 'LUT 強度'),
    'Cloud Color': ('云创色彩', '雲創色彩'),
    'Soft focus': ('柔焦', '柔焦'),
    'Mode look memory': ('按模式记忆风格', '依模式記憶風格'),
    'White Mist': ('白柔', '白柔'),
    'Black Mist': ('黑柔', '黑柔'),
    'Skin softening': ('美颜磨皮', '美顏磨皮'),
    'Low': ('弱', '弱'),
    'Mid': ('中', '中'),
    'Strong': ('强', '強'),
    'Write to NEF': ('NEF 写入', 'NEF 寫入'),
    'OFF (stock)': ('关闭', '關閉'),
    'Video bitrate': ('视频码率', '影片位元率'),
    'Tone mode': ('色调模式', '色調模式'),
    'Gyro e-VR': ('Gyro 电子减震', 'Gyro 電子減震'),
    'Gyroflow data': ('Gyroflow 数据', 'Gyroflow 數據'),
    '3D tracking': ('3D 跟踪', '3D 追蹤'),
    'AF frame colour': ('对焦框颜色', '對焦框顏色'),
    'Subject shield': ('主体防遮挡', '主體防遮擋'),
    'Track recovery': ('跟踪找回', '追蹤找回'),
    'AF jump confirm': ('对焦跳动确认', '對焦跳動確認'),
    'AI face & eye': ('AI 人脸眼部', 'AI 人臉眼部'),
    'AI bird AF': ('AI 鸟类对焦', 'AI 鳥類對焦'),
    'Animal+Bird': ('动物+鸟类', '動物+鳥類'),
    'Bird only': ('纯鸟类', '純鳥類'),
    'Compare': ('对比', '對比'),
    'Enhanced AF-C': ('AF-C 增强', 'AF-C 增強'),
    'Focus limit': ('对焦范围锁', '對焦範圍鎖'),
    'Near = now': ('近限 = 当前距离', '近限 = 目前距離'),
    'Far = now': ('远限 = 当前距离', '遠限 = 目前距離'),
    'Reset this lens': ('重置此镜头', '重置此鏡頭'),
    'Network priority': ('网络优先级', '網路優先級'),
    'Level type': ('水平线类型', '水平線類型'),
    'Custom DISP': ('自定义 DISP', '自訂 DISP'),
    'Red night mode': ('星空红光模式', '星空紅光模式'),
    'Mode 1: Red': ('模式1: 全屏红光', '模式1: 全螢幕紅光'),
    'Mode 1: Dim': ('模式1: 全屏暗红', '模式1: 全螢幕暗紅'),
    'Mode 1: Ultra-dim': ('模式1: 极暗红', '模式1: 極暗紅'),
    'Mode 2: Menu/UI red': ('模式2: 菜单与图标红', '模式2: 選單與圖示紅'),
    'Mode 2: Menu/UI dim': ('模式2: 菜单与图标暗红', '模式2: 選單與圖示暗紅'),
    'Level': ('水平线', '水平線'),
    'Histogram': ('直方图', '直方圖'),
    'Detailed info': ('详细信息', '詳細資訊'),
    'Simple': ('简洁', '簡潔'),
    'Stock lvl': ('原厂水平', '原廠水平'),
    'Hist': ('直方图', '直方圖'),
    'Hist+Stock': ('直方图+原厂', '直方圖+原廠'),
    'Hist+Type A': ('直方图+Type A', '直方圖+Type A'),
    'Detail': ('详细', '詳細'),
    'Detail+Stock': ('详细+原厂', '詳細+原廠'),
    'Detail+Type A': ('详细+Type A', '詳細+Type A'),
    'Detail+Hist': ('详细+直方图', '詳細+直方圖'),
    'All (Stock)': ('全部(原厂)', '全部(原廠)'),
    'All (Type A)': ('全部(Type A)', '全部(Type A)'),
    'Pre-capture': ('预拍摄', '預拍攝'),
    '3 frames': ('3 张', '3 張'), '5 frames': ('5 张', '5 張'),
    'Restart camera': ('请重启相机', '請重啟相機'),
    'No RAW+JPEG': ('不支持 RAW+JPEG', '不支援 RAW+JPEG'),
    'Live Photo': ('实况照片', '實況照片'),
    'No frames': ('没有画面', '沒有畫面'), 'Not ready': ('未就绪', '未就緒'),
    'Cannot switch': ('无法切换', '無法切換'), 'Encoder error': ('编码错误', '編碼錯誤'),
    'Too short': ('时间太短', '時間太短'), 'No JPEG': ('没有 JPEG', '沒有 JPEG'),
    'Clip error': ('视频错误', '視訊錯誤'), 'Write error': ('写入失败', '寫入失敗'),
    'Shutter too slow': ('快门过慢', '快門過慢'),
    'ISO x2: Auto': ('连按ISO切换自动', '連按ISO切換自動'),
    'Default': ('默认', '預設'), 'High': ('较高', '較高'), 'Aggressive': ('更高', '更高'),
    'Reset all lenses': ('重置所有镜头', '重置所有鏡頭'),
    'Disable': ('关闭', '關閉'), 'Enable': ('开启', '開啟'),
    'Enable (AF-C, auto-area)': ('开启（AF-C 自动区域）', '開啟（AF-C 自動區域）'),
    'Standard': ('标准', '標準'),
    'Enhanced': ('增强', '增強'),
    'Native crop': ('原厂裁切', '原廠裁切'),
    'Stock': ('原厂', '原廠'),
    'Balanced': ('均衡', '均衡'),
    'High quality': ('高质量', '高品質'),
    'OK': ('确定', '確定'),
    'Settings not saved': ('设置保存失败', '設定儲存失敗'),
    'Shutter sound': ('快门声音', '快門聲音'),
    'Extensions': ('自定义菜单', '自訂選單'),
    'Photo': ('拍照', '拍照'),
    'Image effects': ('图像效果', '影像效果'),
    'Focus & display': ('对焦与显示', '對焦與顯示'),
    'Video': ('视频', '影片'),
    'Experimental': ('实验', '實驗'),
    'Status': ('状态', '狀態'),
    'Normal': ('正常', '正常'),
    'Check': ('需检查', '需檢查'),
    'Card file': ('卡文件', '卡檔案'),
    'Host': ('宿主固件', '宿主韌體'),
    'Version': ('版本', '版本'),
    'Features': ('功能', '功能'),
    'Settings': ('设置', '設定'),
    'Copyright': ('版权', '版權'),
    'Project': ('项目', '專案'),
    'Built in': ('固件内置', '韌體內建'),
    'Saved': ('已保存', '已儲存'),
    'Not saved': ('未保存', '未儲存'),
    'Battery': ('电池电压', '電池電壓'),
    'Focal length': ('当前焦距', '目前焦距'),
    'Temp LSB': ('温度读数', '溫度讀數'),
    'Uptime': ('开机时长', '開機時長'),
    'Image pool': ('图像内存', '影像記憶體'),
    'UI / View': ('视图状态', '檢視狀態'),
    'Export log': ('导出日志', '匯出日誌'),
    'Auto log': ('自动日志', '自動日誌'),
    'Ready': ('就绪', '就緒'),
    'Failed': ('失败', '失敗'),
    'Inactive': ('未启用', '未啟用'),
    'Volume': ('音量', '音量'),
    'Enabled': ('启用声音', '啟用聲音'),
    'Full press': ('全按声音', '全按聲音'),
    'Half press (Exp.)': ('半按声音(实验)', '半按聲音(實驗)'),
    'Preview half': ('试听半按声音', '試聽半按聲音'),
    'Half volume': ('半按音量', '半按音量'),
    'Sound file': ('声音文件', '聲音檔案'),
    'Preview sound': ('播放声音', '播放聲音'),
    'Reload sound': ('重新加载', '重新載入'),
    'OFF': ('关闭', '關閉'), 'ON': ('开启', '開啟'),
    'None': ('未选择', '未選擇'),
    'File not found': ('找不到文件', '找不到檔案'),
    'Read failed': ('读取失败', '讀取失敗'),
    'Invalid WAV': ('无效的 WAV 文件', '無效的 WAV 檔案'),
    'Close failed': ('关闭文件失败', '關閉檔案失敗'),
    'Sound busy': ('声音正在播放', '聲音正在播放'),
    'Play failed': ('播放失败', '播放失敗'),
    'Audio failed': ('音频错误', '音訊錯誤'),
    'SD Modules': ('SD 卡功能', 'SD 卡功能'),
    'Load CORE.ZMOD': ('加载 CORE.ZMOD', '載入 CORE.ZMOD'),
    'Run module': ('运行功能', '執行功能'),
    'State': ('运行状态', '執行狀態'),
    'No module output': ('暂无输出', '尚無輸出'),
    'Not loaded': ('未加载', '未載入'), 'Loading': ('加载中', '載入中'),
    'Loaded': ('已加载', '已載入'), 'Running': ('运行中', '執行中'),
    'Bad module': ('无效的功能', '無效的功能'),
    'No memory': ('内存不足', '記憶體不足'),
    'Cache unavailable': ('缓存不可用', '快取無法使用'),
    'Init failed': ('初始化失败', '初始化失敗'),
    'No handler': ('缺少事件处理函数', '缺少事件處理函式'),
    'Reboot to reload': ('请重启相机以重新加载', '請重啟相機以重新載入'),
    'Run failed': ('运行失败', '執行失敗'),
    'Host busy': ('功能正在运行', '功能正在執行'),
    'Memory retained': ('内存仍被占用', '記憶體仍被占用'),
}


def utf16_label(text):
    raw = text.encode('utf-16-le')
    if '\0' in text or len(raw) > 48:
        raise ValueError('Native UTF-16 UI labels must fit 24 code units without embedded NUL')
    return raw + b'\0\0'


def check_glyphs(english, hans, hant):
    problems = [f'{name} {text!r} lacks {missing}'
                for text, font, name in ((hans, HANS_FONT, 'Simplified'), (hant, HANT_FONT, 'Traditional'))
                if (missing := missing_glyphs(text, font))]
    if problems:
        raise ValueError(f'Label {english!r} needs glyphs the stock fonts lack: ' + '; '.join(problems))


class TextResources:
    def __init__(self, plan):
        self.plan = plan
        self.records = {}

    def alloc(self, english, translations=None):
        """translations: (Hans, Hant) for a text built at build time (not in TRANSLATIONS)."""
        if english not in self.records:
            hans, hant = translations or TRANSLATIONS.get(english, (english, english))
            check_glyphs(english, hans, hant)
            pointers = [self.plan.alloc(english.encode('ascii') + b'\0'),
                        self.plan.alloc(utf16_label(hans)), self.plan.alloc(utf16_label(hant)),
                        self.plan.alloc(utf16_label(english))]
            self.records[english] = self.plan.alloc(struct.pack('<4I', *pointers))
        return self.records[english]


def prepare(plan, functions):
    c = constant
    native = invoke
    cjk_fonts.add(plan, functions)
    slot_base, style_base = plan.image.words(0x104552c4, 2)
    if plan.image.read(style_base + UNICODE_STYLE*16, 4) != bytes.fromhex('0f240264'):
        raise ValueError('Unexpected native Unicode style')
    if plan.image.read(style_base + UNICODE_OUTLINE_STYLE*16, 12) != bytes.fromhex('1324006402000000ff000000'):
        raise ValueError('Unexpected native Unicode outline style')
    runtime_style = slot_base + 0xe10 + UNICODE_STYLE*16
    runtime_outline_style = slot_base + 0xe10 + UNICODE_OUTLINE_STYLE*16
    functions['text'] = plan.alloc(bytes(224))
    functions['text_ascii'] = plan.alloc(bytes(352))
    functions['text_bind'] = plan.alloc(bytes(160))
    functions['text_entry'] = functions['text']
    functions['entry_select'] = plan.alloc(bytes(128))
    code = f'''
        push {{r4-r6,lr}}; mov r4,r0; mov r5,r1; movs r6,#2;
        {c('r0',LANGUAGE_KEY)} {native(0x10465984)}
        cmp r0,#{SIMPLIFIED}; beq unicode; cmp r0,#{TRADITIONAL}; bne bind;
        unicode: movs r6,#3;
        bind: ldr r0,[r4,#12]; cmp r0,r6; beq put;
        mov r0,r4; movs r1,#0; movs r2,#0; {native(0x104546c2)}
        put: mov r0,r4; mov r1,r5; mov r2,r6; {native(0x104546c2)}
        pop {{r4-r6,pc}};
    '''
    plan.put(functions['text_bind'], assemble(code, functions['text_bind'], 160))
    code = f'''
        push {{r4-r7,lr}}; mov r4,r0; mov r5,r1; mov r6,r2;
        {c('r0',LANGUAGE_KEY)} {native(0x10465984)}
        cmp r0,#{SIMPLIFIED}; beq hans; cmp r0,#{TRADITIONAL}; beq hant;
        ldr r0,[r4]; mov r1,r5; mov r2,r6; {native(0x10454efe)} b done;
        hans: movs r7,#{HANS_FONT}; ldr r0,[r4,#4]; b chinese;
        hant: movs r7,#{HANT_FONT}; ldr r0,[r4,#8];
        chinese: mov r1,r5; cmp r6,#{OUTLINE_STYLE}; beq chinese_out;
        movs r2,#{UNICODE_STYLE}; {native(0x10454f5a)}
        {c('r0',runtime_style)} strb r7,[r0]; b done;
        chinese_out: movs r2,#{UNICODE_OUTLINE_STYLE}; {native(0x10454f5a)}
        {c('r0',runtime_outline_style)} strb r7,[r0];
        done: pop {{r4-r7,pc}};
    '''
    plan.put(functions['text'], assemble(code, functions['text'], 224))
    # Runtime text (module output, card mod menus): ASCII in other languages; in Chinese
    # UTF-8 (Core API v6 mod menus pass Chinese text), converted to a bounded UTF-16 copy
    # for the Chinese fonts. ASCII is its own UTF-8. Sequences past the BMP and broken
    # ones show '?'; a stray continuation byte is skipped.
    code = f'''
        push {{r4-r7,lr}}; sub sp,#56; mov r4,r0; mov r5,r1; mov r6,r2;
        {c('r0',LANGUAGE_KEY)} {native(0x10465984)}
        cmp r0,#{SIMPLIFIED}; beq hans; cmp r0,#{TRADITIONAL}; beq hant;
        mov r0,r4; mov r1,r5; mov r2,r6; {native(0x10454efe)} b done;
        hans: movs r7,#{HANS_FONT}; b chinese;
        hant: movs r7,#{HANT_FONT};
        chinese: mov r0,sp; movs r2,#24;
        copy: ldrb r1,[r4],#1; cmp r1,#0x80; blo store;
        cmp r1,#0xC0; blo copy;
        cmp r1,#0xE0; bhs three;
        ldrb r3,[r4]; and r12,r3,#0xC0; cmp r12,#0x80; bne bad; adds r4,#1;
        and r1,r1,#0x1F; and r3,r3,#0x3F; orr r1,r3,r1,lsl #6; b store;
        three: cmp r1,#0xF0; bhs bad;
        ldrb r3,[r4]; and r12,r3,#0xC0; cmp r12,#0x80; bne bad;
        ldrb lr,[r4,#1]; and r12,lr,#0xC0; cmp r12,#0x80; bne bad; adds r4,#2;
        and r1,r1,#0x0F; and r3,r3,#0x3F; and lr,lr,#0x3F;
        lsls r1,r1,#12; orr r1,r1,r3,lsl #6; orr r1,r1,lr; b store;
        bad: movs r1,#63;
        store: strh r1,[r0],#2; cmp r1,#0; beq put;
        subs r2,#1; bne copy; movs r1,#0; strh r1,[r0];
        put: mov r0,sp; mov r1,r5; cmp r6,#{OUTLINE_STYLE}; beq put_out;
        movs r2,#{UNICODE_STYLE}; {native(0x10454f5a)}
        {c('r0',runtime_style)} strb r7,[r0]; b done;
        put_out: movs r2,#{UNICODE_OUTLINE_STYLE}; {native(0x10454f5a)}
        {c('r0',runtime_outline_style)} strb r7,[r0];
        done: add sp,#56; pop {{r4-r7,pc}};
    '''
    plan.put(functions['text_ascii'], assemble(code, functions['text_ascii'], 352))
    return TextResources(plan)


def configure_entry(plan, functions, ascii_controls, unicode_controls, name='entry_select'):
    """Select matching row metadata before stock setup creates its widgets."""
    c = constant
    code = f'''
        push {{r4,lr}}; mov r4,r0;
        {c('r0',LANGUAGE_KEY)} {invoke(0x10465984)}
        cmp r0,#{SIMPLIFIED}; beq unicode; cmp r0,#{TRADITIONAL}; beq unicode;
        {c('r1',ascii_controls)} b put;
        unicode: {c('r1',unicode_controls)}
        put: ldr r0,[r4,#40]; str r1,[r0,#12]; mov r0,r4;
        pop {{r4,pc}};
    '''
    plan.put(functions[name], assemble(code, functions[name], 128))


def row_code(functions, setup_object, entry_id, owned_pages, native=()):
    """Replace a prefetched setup entry descriptor before native construction.

    Setup's initialization callback can run after the caller has fetched the
    row pointer. Updating metadata alone only fixes subsequent refreshes.
    Replace saved r1 for this call; both descriptor tables remain read-only.
    Direct rows in `native` shooting menus get the same treatment by row number.
    """
    c = constant
    call = lambda name: invoke(functions[name])
    owned = ''.join(f"{c('r4', (page << 16) | 2)} cmp r3,r4; beq labels;"
                    for page in owned_pages)
    menus = ''
    for number, menu in enumerate(native):
        following = f'native{number+1}' if number + 1 < len(native) else 'owned'
        matches = ''.join(f"{c('r4',ident)} cmp r3,r4; bne skip{number}_{row}; movs r4,#{menu['first_row']+row}; b fix{number}; skip{number}_{row}:"
                          for row, ident in enumerate(menu['ids']))
        menus += f'''native{number}: {c('r4',menu['object'])} cmp r0,r4; bne {following};
            ldrh r3,[r1,#24]; {matches} b restore;
            fix{number}: {call(menu['select'])} {call('labels')}
            ldr r0,[sp]; ldr r1,[r0,#40]; ldr r1,[r1,#12];
            movs r3,#28; mla r1,r4,r3,r1; str r1,[sp,#4]; b restore;'''
    first = 'native0' if native else 'owned'
    return f'''
        push {{r0-r4,lr}}; {c('r4',setup_object)} cmp r0,r4; bne {first};
        ldrh r3,[r1,#24]; {c('r4',entry_id)} cmp r3,r4; bne restore;
        {call('entry_select')} {call('labels')}
        ldr r0,[sp]; ldr r1,[r0,#40]; ldr r1,[r1,#12];
        {c('r4',38*28)} add r1,r4; str r1,[sp,#4]; b restore;
        {menus}
        owned: ldr r3,[r0]; {owned} b restore;
        labels: {call('labels')}
        restore: pop {{r0-r4,lr}}; push.w {{r0-r11,lr}};
        mov r7,r0; ldr r0,[r0,#40];
        .balign 4; ldr.w pc,[pc,#0]; .word 0x1045e345;
    '''
