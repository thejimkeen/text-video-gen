#!/usr/bin/env python3
"""动效词表单一数据源：名字/说明/参数定义。GET /motions 据此返回，
前端下拉与参数输入据此生成。名字必须与 engine_skia.MOTIONS 一致（test_gui.py 校验）。
参数定义: name 键名, label 中文名, type number/text, default 默认, min/max/step 数值范围。
"""
def _p(name, label, default, mn=None, mx=None, step=None, typ="number"):
    d = {"name": name, "label": label, "type": typ, "default": default}
    if mn is not None: d["min"] = mn
    if mx is not None: d["max"] = mx
    if step is not None: d["step"] = step
    return d

SIZE = _p("size", "字号", 150, 40, 320, 2)

MOTION_DEFS = [
    {"name": "逐字弹跳", "desc": "大标题逐字升起，带回弹", "params": [
        SIZE, _p("step", "字间隔(秒)", 0.09, 0.02, 0.4, 0.01)]},
    {"name": "整行滑入", "desc": "一行字从侧面滑入并淡入", "params": [
        SIZE, _p("distance", "滑入距离(px)", 90, 0, 400, 10)]},
    {"name": "淡入", "desc": "透明度从 0 到 1", "params": [SIZE]},
    {"name": "盖章砸入", "desc": "标题放大落下、震动后定格", "params": [
        SIZE, _p("from_scale", "起始倍率", 2.6, 1.2, 4, 0.1),
        _p("shake", "震动幅度(px)", 13, 0, 40, 1)]},
    {"name": "数字滚动", "desc": "数字从 0 缓动滚到目标值", "params": [
        _p("target", "目标值", 100, 0, 100000000, 1),
        _p("count_seconds", "滚动时长(秒)", 2.0, 0.5, 8, 0.1),
        _p("prefix", "前缀", "", typ="text"), _p("suffix", "后缀", "", typ="text"),
        _p("number_size", "数字字号", 210, 60, 400, 2)]},
    {"name": "均衡器柱", "desc": "一排柱子按正弦跳动", "params": [
        _p("bars", "柱数", 24, 4, 60, 1), _p("amplitude", "幅度(px)", 150, 20, 400, 5)]},
    {"name": "粒子场", "desc": "背景粒子缓慢上浮加漂移", "params": [
        SIZE, _p("count", "粒子数", 90, 10, 400, 5),
        _p("alpha", "透明度", 0.35, 0.05, 1, 0.05)]},
    {"name": "旋转虚线环", "desc": "虚线圆环旋转，中心呼吸光点", "params": [
        SIZE, _p("radius", "半径(px)", 150, 40, 400, 5),
        _p("speed", "转速(度/秒)", 24, 0, 180, 2)]},
    {"name": "形状变形", "desc": "圆→方→三角连续变形并旋转", "params": [
        SIZE, _p("radius", "半径(px)", 130, 40, 400, 5),
        _p("period", "周期(秒)", 3, 1, 10, 0.5)]},
    {"name": "跑马灯", "desc": "文字横向无缝滚动", "params": [
        _p("size", "字号", 64, 24, 160, 2), _p("speed", "速度(px/秒)", 260, 40, 800, 10)]},
    {"name": "卡片弹入", "desc": "卡片带旋转依次弹入（画面文案用 | 分隔每张卡）", "params": [
        _p("hot_index", "高亮卡序号(0起,-1无)", -1, -1, 9, 1)]},
    {"name": "下划线生长", "desc": "色条从左向右展开", "params": [
        SIZE, _p("length", "长度(px)", 700, 100, 1600, 20)]},
    {"name": "斜切色块", "desc": "斜边色块扫入并停驻为背景带", "params": [
        SIZE, _p("width", "色块宽(px)", 520, 100, 1200, 20)]},
    {"name": "点阵", "desc": "规则点阵装饰", "params": [
        SIZE, _p("cols", "列数", 14, 2, 40, 1), _p("rows", "行数", 8, 2, 24, 1)]},
    {"name": "卡片嵌入", "desc": "图片放进圆角卡片（需选素材）", "params": [
        _p("size", "字号", 128, 40, 320, 2),
        _p("image_width", "图宽(px)", 700, 200, 1400, 10),
        _p("image_height", "图高(px)", 500, 150, 1000, 10)]},
    {"name": "Ken Burns", "desc": "静态图缓慢推近/拉远（需选素材）", "params": [
        _p("size", "字号", 150, 40, 320, 2),
        _p("image_width", "图宽(px)", 680, 200, 1400, 10),
        _p("image_height", "图高(px)", 680, 150, 1000, 10),
        _p("from_zoom", "起始倍率", 1.0, 0.8, 2, 0.05),
        _p("to_zoom", "结束倍率", 1.15, 0.8, 2.5, 0.05)]},
    {"name": "全屏铺底", "desc": "图片铺满整幕作底图，压暗后标题压上（需选素材）", "params": [
        SIZE, _p("dim", "压暗程度", 0.45, 0, 0.85, 0.05)]},
    {"name": "荧光笔划线", "desc": "半透明色带划过关键词", "params": [
        _p("size", "字号", 190, 40, 320, 2),
        _p("highlight", "要划的词", "", typ="text")]},
    {"name": "粒子爆开", "desc": "中心粒子向外爆开，带重力下落", "params": [
        _p("size", "字号", 220, 40, 400, 2), _p("count", "粒子数", 130, 10, 500, 5)]},
    {"name": "定格封面", "desc": "最后一帧构图可直接当封面图", "params": [SIZE]},
    {"name": "逐词跟读", "desc": "整句逐字点亮，跟着旁白节奏走", "params": [SIZE]},
    {"name": "滚动换词", "desc": "句式固定、一个词上下滚动轮换（画面文案写 前缀{}后缀）", "params": [
        SIZE, _p("words", "轮换词(逗号分隔)", "成本,库存,风险", typ="text"),
        _p("interval", "轮换间隔(秒)", 1.2, 0.4, 5, 0.1)]},
    {"name": "轮廓描边", "desc": "线条沿轮廓生长（走势/箭头/圆/方/三角）", "params": [
        SIZE, _p("shape", "形状", "走势", typ="text"),
        _p("radius", "大小(px)", 240, 60, 520, 10), _p("width", "线宽(px)", 10, 2, 40, 1)]},
    {"name": "焦点转移", "desc": "画面虚化位移再拉回清晰（选了素材则作用于图）", "params": [
        SIZE, _p("blur", "虚化程度", 14, 0, 40, 1), _p("shift", "位移(px)", 26, 0, 120, 2)]},
    {"name": "接触光晕", "desc": "标题砸入、落点发光扩散", "params": [
        SIZE, _p("radius", "光晕半径(px)", 460, 100, 1000, 20)]},
    {"name": "板书模板", "desc": "人物在后、荧光板书逐字写出（画面文案第一行标题、其余逐行要点；人物图可选，不选使用默认老师）", "params": [
        _p("title_size", "标题字号", 84, 36, 160, 2),
        _p("body_size", "板书字号", 56, 30, 120, 2),
        _p("glow", "发光强度", 12, 0, 30, 1),
        _p("pen_size", "笔尖光点(px)", 7, 2, 20, 1),
        _p("line_gap", "行距(px)", 170, 80, 280, 5),
        _p("person_side", "人物位置(右/左)", "右", typ="text"),
        _p("person_zoom", "人物推近倍率", 1.06, 1, 1.35, 0.01),
        _p("dim", "背景压暗", 0.18, 0, 0.8, 0.02),
        _p("colors", "要点颜色(青,黄,绿,粉)", "青,黄,绿,粉", typ="text")]},
]

TRANSITIONS = ["硬切", "条带", "分屏弯折", "粗像素切割"]
STYLES = ["纸面", "深底", "钴蓝", "墨黑金", "暖橙", "青绿", "雾紫", "报纸红", "海军蓝"]
VOICES = ["纪实男声", "成熟男声", "磁性男声", "青年男声", "嘉岚女声", "温柔女声", "新闻女声", "甜美女声", "无"]
BGMS = ["carefree", "sneaky", "shuffle", "elevator", "forecast", "无"]

def motions_payload():
    return {"motions": MOTION_DEFS, "transitions": TRANSITIONS,
            "styles": STYLES, "voices": VOICES, "bgms": BGMS}
