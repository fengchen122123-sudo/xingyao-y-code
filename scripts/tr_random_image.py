# -*- coding: utf-8 -*-
"""垫图改图：调用 TokenRhythm /v1/images/edits，用随机指令修改一张底图并下载到本地。

对应平台工具 tokenrhythm_edit_image 的能力：
    上传 1 张原图（≤10MB，jpg/jpeg/png）+ 文字指令 → 返回改好的图并立即下载转存。

（原实现走的是 /v1/images/generations 文生图，已按要求换成垫图改图。）

用法：
    $env:TOKENRHYTHM_API_KEY = "sk_tr_xxx"
    python tr_random_image.py                       # 底图自动取同目录最近的图片，指令随机
    python tr_random_image.py -i src.png            # 指定底图
    python tr_random_image.py -i src.png -p "把背景换成雪景"
"""
import argparse
import os
import random
import sys
from datetime import datetime

import requests

BASE_URL = "https://tokenrhythm.studio"
DEFAULT_MODEL = "qwen-image-2.0"
MAX_UPLOAD_MB = 10      # 接口上限
BIG_IMAGE_WARN_MB = 1.0  # 实测：>1MB 的底图易触发上游 Failed to download image
IMAGE_EXTS = (".png", ".jpg", ".jpeg")

# 随机改图指令池
PROMPTS = [
    "把背景换成绚烂星空，保留主体，电影感光效，细节丰富",
    "色调改成清晨薄雾中的金色阳光，胶片质感，超高清",
    "背景换成赛博朋克霓虹夜景，积水街道倒映灯光，保留主体",
    "氛围改成深蓝海底，梦幻生物荧光，暗调背景，高清细节",
    "背景换成日出时分的红色砂岩峡谷，暖色调，风光摄影质感",
    "风格改成蒸汽朋克插画，加入齿轮与黄铜细节，保留构图",
    "场景改成雪夜森林中的小木屋，窗口透出暖橙光，星空下炊烟袅袅",
    "画面改成翡翠绿与鎏金交织的大理石流体质感，奢华 4k",
]


def build_parser():
    p = argparse.ArgumentParser(
        description="TokenRhythm 垫图改图（对应平台工具 tokenrhythm_edit_image）"
    )
    p.add_argument("-i", "--image", default=None,
                   help="底图路径；默认取脚本同目录下最近修改的一张图片")
    p.add_argument("-p", "--prompt", default=None, help="改图指令；默认从随机指令池挑一条")
    p.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"模型，默认 {DEFAULT_MODEL}")
    p.add_argument("-s", "--size", default=None, help="输出尺寸，如 1024x1024；留空沿用服务端默认")
    p.add_argument("-o", "--out", default=None, help="输出文件路径；默认存到脚本同目录")
    p.add_argument("--api-key", default=None, help="临时覆盖 API Key（默认读环境变量 TOKENRHYTHM_API_KEY）")
    p.add_argument("--base-url", default=BASE_URL, help="自定义站点地址")
    p.add_argument("--timeout", type=int, default=180, help="超时秒数")
    return p


def pick_default_image(work_dir):
    """没传 -i 时，取同目录下最近修改的一张图片作底图。"""
    cands = [
        os.path.join(work_dir, name)
        for name in os.listdir(work_dir)
        if name.lower().endswith(IMAGE_EXTS) and os.path.isfile(os.path.join(work_dir, name))
    ]
    return max(cands, key=os.path.getmtime) if cands else None


def main():
    args = build_parser().parse_args()
    work_dir = os.path.dirname(os.path.abspath(__file__))

    key = args.api_key or os.environ.get("TOKENRHYTHM_API_KEY")
    if not key:
        print("ERROR: TOKENRHYTHM_API_KEY 未设置（也可用 --api-key 传入）")
        return 2

    img_path = os.path.abspath(args.image) if args.image else pick_default_image(work_dir)
    if not img_path:
        print("ERROR: 没有可用底图，请用 -i/--image 指定")
        return 2
    if not os.path.isfile(img_path):
        print(f"ERROR: 底图不存在：{img_path}")
        return 2

    ext = os.path.splitext(img_path)[1].lower()
    if ext not in IMAGE_EXTS:
        print(f"ERROR: 底图格式不支持（{ext or '无扩展名'}），仅支持 png / jpg / jpeg")
        return 2

    size_mb = os.path.getsize(img_path) / 1024 / 1024
    if size_mb > MAX_UPLOAD_MB:
        print(f"ERROR: 底图 {size_mb:.1f}MB 超过 {MAX_UPLOAD_MB}MB 上限，请先压缩")
        return 2
    if size_mb > BIG_IMAGE_WARN_MB:
        print(f"WARN: 底图 {size_mb:.2f}MB 偏大，实测易触发上游 Failed to download image，"
              f"失败时先压缩再试")

    prompt = args.prompt or random.choice(PROMPTS)
    print("IMAGE:", img_path)
    print("PROMPT:", prompt)

    ctype = "image/png" if ext == ".png" else "image/jpeg"
    with open(img_path, "rb") as fh:
        content = fh.read()

    fields = {"model": args.model, "prompt": prompt}
    if args.size:
        fields["size"] = args.size
    files = {"image": (f"image{ext}", content, ctype)}

    resp = requests.post(
        args.base_url.rstrip("/") + "/v1/images/edits",
        headers={"Authorization": f"Bearer {key}"},
        data=fields,
        files=files,
        timeout=args.timeout,
    )
    if resp.status_code >= 400:
        print(f"ERROR: HTTP {resp.status_code} {resp.text[:500]}")
        return 4

    d = resp.json()
    if not d.get("data"):
        print("ERROR: 响应里没有图片数据 ->", resp.text[:500])
        return 4

    url = d["data"][0]["url"]
    print("URL:", url)
    print("COST:", d.get("cost_cny"))

    # 签名链接 24 小时过期，立刻下载转存
    img = requests.get(url, timeout=args.timeout)
    img.raise_for_status()

    out_path = args.out or os.path.join(
        work_dir, "tokenrhythm_edit_result_{0}.png".format(
            datetime.now().strftime("%Y%m%d_%H%M%S"))
    )
    with open(out_path, "wb") as f:
        f.write(img.content)
    print("SAVED:", out_path, len(img.content), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
