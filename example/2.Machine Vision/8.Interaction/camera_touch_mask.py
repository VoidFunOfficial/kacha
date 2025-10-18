'''
实验名称：摄像头取景 + 触摸涂抹保留
实验平台：01Studio CanMV K230（建议配套2.4寸或3.5寸MIPI电容触摸屏）
说明：
  - 屏幕实时显示摄像头内容；
  - 按下按键拍照进入涂抹模式；
  - 在屏幕上用手指涂抹需要保留的区域；
  - 按下屏幕右下角的OK按钮后，只保留涂抹区域，其余变黑；
  - 支持清空涂抹（Clear）。

提示：
  1）脚本默认将LCD分辨率设置为640x480（2.4寸屏），如果是3.5寸屏请将lcd_width改为800。
  2）默认按键使用GPIO21（参考按键例程）。
'''

import time
import sys
import image
import ulab.numpy as np

from media.sensor import *
from media.display import *
from media.media import *
from machine import TOUCH, Pin, FPIOA

# ---------------------- 可配置参数 ----------------------
# 若使用3.5寸MIPI屏，将lcd_width改为800
lcd_width  = 640
lcd_height = 480

# 画笔半径（像素）
BRUSH = 12
# UI按钮尺寸
BTN_W, BTN_H = 90, 40

# ---------------------- 初始化外设 ----------------------
# 触摸屏
try:
    tp = TOUCH(0)
except Exception as e:
    print("TOUCH init failed:", e)
    tp = None

# 按键（参考按键例程，将GPIO21配置为普通GPIO并上拉）
fpioa = FPIOA()
fpioa.set_function(21, FPIOA.GPIO21)
KEY = Pin(21, Pin.IN, Pin.PULL_UP)

def key_pressed():
    if KEY.value() == 0:
        time.sleep_ms(10)
        return KEY.value() == 0
    return False

# 摄像头
sensor = Sensor(width=1280, height=960)  # 4:3 物理窗口，后续设置帧到640x480方便与LCD坐标一致
sensor.reset()
sensor.set_framesize(width=640, height=480)
sensor.set_pixformat(Sensor.RGB565)

# 显示
Display.init(Display.ST7701, width=lcd_width, height=lcd_height, to_ide=True)
MediaManager.init()

sensor.run()

# 用于3.5寸LCD时，图像居中显示的偏移；2.4寸时为0
x_off = round((lcd_width - sensor.width()) / 2)
y_off = round((lcd_height - sensor.height()) / 2)

# ---------------------- 工具函数 ----------------------

def in_rect(x, y, rx, ry, rw, rh):
    return (x >= rx) and (y >= ry) and (x < rx + rw) and (y < ry + rh)

# 将触摸坐标转换为图像坐标（考虑居中偏移）
def touch_to_img(pt):
    if pt is None:
        return None
    xi = pt.x - x_off
    yi = pt.y - y_off
    if 0 <= xi < sensor.width() and 0 <= yi < sensor.height():
        return xi, yi
    return None

# 绘制UI按钮到显示图像上
# btn_ok：右下角；btn_clear：左下角

def draw_ui(img_disp):
    # OK按钮
    ok_x = sensor.width() - BTN_W - 10
    ok_y = sensor.height() - BTN_H - 10
    img_disp.draw_rectangle(ok_x, ok_y, BTN_W, BTN_H, color=(0, 255, 0), thickness=3, fill=False)
    img_disp.draw_string_advanced(ok_x + 20, ok_y + 5, 28, "OK", color=(0, 255, 0))

    # Clear按钮
    cl_x = 10
    cl_y = sensor.height() - BTN_H - 10
    img_disp.draw_rectangle(cl_x, cl_y, BTN_W, BTN_H, color=(255, 255, 0), thickness=3, fill=False)
    img_disp.draw_string_advanced(cl_x + 8, cl_y + 5, 28, "Clear", color=(255, 255, 0))

# 计算最终结果：将未涂抹像素置黑
# 说明：这里使用逐像素处理，分辨率为640x480时一次处理耗时可接受

def apply_mask(captured_img, mask_img):
    w = sensor.width()
    h = sensor.height()

    # 结果图从原图拷贝一份
    try:
        result = captured_img.copy()
    except Exception:
        # 若固件不支持copy，退化为在原图上操作（注意将不会保留涂抹前的纯净图）
        result = captured_img

    # 逐像素置黑（BGR/RGB565都可用(0,0,0)表示黑色）
    for y in range(h):
        for x in range(w):
            # 只要mask任一通道非零即视为被涂抹
            m = mask_img.get_pixel(x, y)
            # m 可能是长度为4（ARGB）或3（RGB）的tuple
            keep = False
            if isinstance(m, tuple):
                for v in m:
                    if v != 0:
                        keep = True
                        break
            else:
                keep = (m != 0)
            if not keep:
                result.set_pixel(x, y, (0, 0, 0))
    return result

# ---------------------- 主循环 ----------------------
STATE_LIVE = 0      # 实时预览
STATE_PAINT = 1     # 涂抹
STATE_RESULT = 2    # 结果显示

state = STATE_LIVE

captured = None       # 原始抓拍图
display_img = None    # 用于绘制UI与涂抹轨迹的图
mask_np = None        # ARGB遮罩 numpy 数组（H, W, 4）
mask_img = None       # ARGB遮罩 image.Image（与mask_np共享内存）

last_pt = None        # 上一次触摸点（图像坐标）

clock = time.clock()

while True:
    clock.tick()

    if state == STATE_LIVE:
        img = sensor.snapshot()
        # 引导文字
        img.draw_string_advanced(10, 10, 28, "Press KEY to capture", color=(255, 255, 255))
        Display.show_image(img, x=x_off, y=y_off)

        # 进入抓拍
        if key_pressed():
            # 等待按键抬起
            while KEY.value() == 0:
                pass
            try:
                captured = img.copy()
            except Exception:
                # 若不支持copy，直接使用当前帧对象（注意后续修改会影响原图）
                captured = img

            # 显示用图（避免直接在原图上作画）
            try:
                display_img = captured.copy()
            except Exception:
                display_img = captured

            # 创建空遮罩（ARGB格式，便于可视化/判断涂抹区域）
            mask_np = np.zeros((sensor.height(), sensor.width(), 4), dtype=np.uint8)
            mask_img = image.Image(sensor.width(), sensor.height(), image.ARGB8888, alloc=image.ALLOC_REF, data=mask_np)

            # 进入涂抹模式
            last_pt = None
            state = STATE_PAINT

    elif state == STATE_PAINT:
        # 读取触摸
        pt_raw = None
        if tp:
            p = tp.read()
            if p != ():
                pt_raw = p[0]

        # 将触摸坐标映射到图像
        cur_pt = touch_to_img(pt_raw) if pt_raw else None

        # 实时在显示图与遮罩上画轨迹
        if cur_pt is not None:
            # 检测按钮点击
            img_x, img_y = cur_pt
            # OK按钮位置（图像坐标）
            ok_x = sensor.width() - BTN_W - 10
            ok_y = sensor.height() - BTN_H - 10
            # Clear按钮位置
            cl_x = 10
            cl_y = sensor.height() - BTN_H - 10

            if in_rect(img_x, img_y, ok_x, ok_y, BTN_W, BTN_H):
                # 计算结果
                result = apply_mask(captured, mask_img)
                Display.show_image(result, x=x_off, y=y_off)
                state = STATE_RESULT
                # 等待抬手，避免误触
                time.sleep_ms(300)
                continue

            if in_rect(img_x, img_y, cl_x, cl_y, BTN_W, BTN_H):
                # 清空遮罩与显示
                try:
                    display_img = captured.copy()
                except Exception:
                    display_img = captured
                mask_np[:, :, :] = 0
                mask_img = image.Image(sensor.width(), sensor.height(), image.ARGB8888, alloc=image.ALLOC_REF, data=mask_np)
                last_pt = None
                # 直接落下继续画
            else:
                # 画线（上一点->当前点），显示图和遮罩同步绘制
                if last_pt is None:
                    lx, ly = img_x, img_y
                else:
                    lx, ly = last_pt
                # 在用于显示的图上画轨迹（洋红色）
                display_img.draw_line(lx, ly, img_x, img_y, color=(255, 0, 255), thickness=BRUSH*2)
                # 在遮罩上画轨迹（设置为非零即可，这里用白色）
                mask_img.draw_line(lx, ly, img_x, img_y, color=(255, 255, 255, 255), thickness=BRUSH*2)
                last_pt = (img_x, img_y)
        else:
            # 抬手
            last_pt = None

        # 每帧都重画UI
        draw_ui(display_img)
        Display.show_image(display_img, x=x_off, y=y_off)

    elif state == STATE_RESULT:
        # 显示结果，等待按键返回预览
        if key_pressed():
            while KEY.value() == 0:
                pass
            state = STATE_LIVE

    # 打印FPS
    # print(clock.fps())
