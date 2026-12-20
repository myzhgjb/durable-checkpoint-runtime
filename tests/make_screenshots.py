"""生成真实运行截图：微软雅黑渲染中文，subprocess 捕获输出 (stderr=STDOUT)。
专用解释器: C:/Users/mayuzhou/.workbuddy/binaries/python/envs/default/Scripts/python.exe
"""
import subprocess
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SHOT_DIR = ROOT / "screenshots"
SHOT_DIR.mkdir(exist_ok=True)
FONT_PATH = "C:/Windows/Fonts/msyh.ttc"
PY = sys.executable
TITLE_NAME = "持久化检查点运行时"
MODULE = "checkpoint_runtime"
FONT_TITLE = ImageFont.truetype(FONT_PATH, 26)
FONT_BODY = ImageFont.truetype(FONT_PATH, 17)
WIDTH = 1080
LINE_H = 26

def run(cmd):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")

def wrap(text):
    out, cur = [], ""
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    for ch in text:
        if ch == "\n":
            out.append(cur); cur = ""
            continue
        trial = cur + ch
        if probe.textlength(trial, font=FONT_BODY) > WIDTH - 60 and cur:
            out.append(cur); cur = ch
        else:
            cur = trial
    if cur:
        out.append(cur)
    return out or [""]

def render(title, body, filename):
    lines = []
    for raw in body.splitlines():
        lines.extend(wrap(raw))
    height = min(90 + LINE_H * len(lines) + 30, 4200)
    img = Image.new("RGB", (WIDTH, height), (18, 20, 28))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, WIDTH, 64], fill=(30, 43, 74))
    d.text((28, 16), title, font=FONT_TITLE, fill=(235, 240, 255))
    y = 82
    for line in lines:
        if y + LINE_H > height - 10:
            break
        d.text((30, y), line, font=FONT_BODY, fill=(200, 220, 245))
        y += LINE_H
    path = SHOT_DIR / filename
    img.save(str(path))
    print(f"saved {path.name} ({WIDTH}x{height})")

def main():
    demo = run([PY, "src/" + MODULE + ".py"])
    render(TITLE_NAME + " · 真实运行输出", demo.stdout, "01-demo-output.png")
    tests = run([PY, "-m", "unittest", "discover", "-s", "tests", "-v"])
    tail = "\n".join(tests.stdout.splitlines()[-24:])
    render(TITLE_NAME + " · unittest 测试结果", tail, "02-unittest-result.png")
    print(f"demo_rc={demo.returncode} tests_rc={tests.returncode}")

if __name__ == "__main__":
    main()
