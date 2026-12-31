"""원본 이미지를 글마다 조금씩 다르게 '세탁'해서 OneNote 페이지에 넣을 데이터로 만든다.
이미지 세탁기 방식: 크기·자르기 그대로, 눈에 안 보이는 변화만 (밝기·대비·채도·선명도 ±1~2%, 채널 틴트 ±0.4%,
0.2~0.6% 줄였다 원래 크기로, 픽셀 10%만 밝기 ±1) → 높은 화질로 다시 저장. 메타데이터 없음."""
import base64
import io
import os
import random

EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif')
MAX_W_PT = 525      # OneNote 표시 폭 상한 = 로앤굿 본문 폭 700px (원본 픽셀은 줄이지 않음)


def list_images(folder):
    """폴더의 이미지 파일 (파일 이름순: 1.jpg, 2.jpg … 순서가 곧 글 안 순서)"""
    if not folder or not os.path.isdir(folder):
        return []
    return [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.lower().endswith(EXTS)]


def _noise(im, rnd):
    """픽셀 약 10%만 밝기 ±1 (세 채널 같이 → 색 점이 안 생김)"""
    from PIL import Image, ImageChops
    r = Image.frombytes('L', im.size, os.urandom(im.width * im.height))
    up = r.point(lambda v: 1 if v < 13 else 0).convert('RGB')          # 약 5% +1
    dn = r.point(lambda v: 1 if 13 <= v < 26 else 0).convert('RGB')    # 약 5% -1
    return ImageChops.subtract(ImageChops.add(im, up), dn)


def _shift(im, rnd):
    """무늬 없는 가장자리(단색 배경)에만 그 색으로 1.5~2.5% 여백을 붙였다가 원래 크기로 → 내용이 살짝 작아지고 옮겨짐.
    눈에는 안 보이지만 '비슷한 이미지' 지문(dHash)이 256칸 중 40칸 넘게 바뀜. 사진처럼 가장자리에 무늬가 있으면 건너뜀"""
    from PIL import ImageOps, ImageStat
    w, h = im.size
    k = max(2, int(min(w, h) * 0.03))
    edges = {'l': (0, 0, k, h), 't': (0, 0, w, k), 'r': (w - k, 0, w, h), 'b': (0, h - k, w, h)}
    flat = {}
    for side, box in edges.items():
        st = ImageStat.Stat(im.crop(box))
        if max(st.stddev) < 6:
            flat[side] = tuple(int(v) for v in st.mean)
    if not flat:
        return im
    pad = {'l': 0, 't': 0, 'r': 0, 'b': 0}
    for side in rnd.sample(sorted(flat), min(2, len(flat))):
        pad[side] = int((w if side in 'lr' else h) * rnd.uniform(0.015, 0.025))
    side0 = next(sd for sd in pad if pad[sd])
    out = ImageOps.expand(im, border=(pad['l'], pad['t'], pad['r'], pad['b']), fill=flat[side0])
    for side, box in edges.items():   # 붙인 여백을 각 변 원래 색으로
        if pad[side] and flat[side] != flat[side0]:
            W, H = out.size
            out.paste(flat[side], {'l': (0, 0, pad['l'], H), 't': (0, 0, W, pad['t']),
                                   'r': (W - pad['r'], 0, W, H), 'b': (0, H - pad['b'], W, H)}[side])
    return out.resize((w, h), __import__('PIL.Image', fromlist=['Image']).LANCZOS)


def wash(path, rnd=random):
    """→ (base64, 폭pt, 높이pt, 형식 'png'|'jpg')"""
    from PIL import Image, ImageEnhance, ImageOps
    with Image.open(path) as raw:
        im = ImageOps.exif_transpose(raw)
        if im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info):
            bg = Image.new('RGB', im.size, 'white')       # 투명 부분은 흰 바탕
            bg.paste(im.convert('RGBA'), mask=im.convert('RGBA').split()[3]); im = bg
        else:
            im = im.convert('RGB')
    w, h = im.size
    im = _shift(im, rnd)
    im = ImageEnhance.Brightness(im).enhance(1 + rnd.uniform(-0.012, 0.012))
    c = 1 + rnd.uniform(-0.012, 0.012)                    # 대비: 기준 128 고정
    im = im.point([max(0, min(255, int(128 + (v - 128) * c + 0.5))) for v in range(256)] * 3)
    im = ImageEnhance.Color(im).enhance(1 + rnd.uniform(-0.015, 0.015))
    im = ImageEnhance.Sharpness(im).enhance(1 + rnd.uniform(-0.02, 0.02))
    tint = [1 + rnd.uniform(-0.004, 0.004) for _ in range(3)]
    im = im.point([max(0, min(255, int(v * t + 0.5))) for t in tint for v in range(256)])
    s = rnd.uniform(0.994, 0.998)
    im = im.resize((max(4, int(w * s)), max(4, int(h * s))), Image.LANCZOS).resize((w, h), Image.LANCZOS)
    im = _noise(im, rnd)
    buf = io.BytesIO()
    if path.lower().endswith('.png'):                     # 글자 많은 그래픽은 PNG 그대로 (번짐 없음)
        im.save(buf, 'PNG'); fmt = 'png'
    else:
        im.save(buf, 'JPEG', quality=rnd.randint(92, 97), subsampling=0); fmt = 'jpg'
    k = min(1.0, MAX_W_PT / (w * 0.75))                   # px → pt
    return base64.b64encode(buf.getvalue()).decode(), round(w * 0.75 * k, 1), round(h * 0.75 * k, 1), fmt


def wash_folder(folder):
    out = []
    for p in list_images(folder):
        try:
            out.append(wash(p))
        except Exception as e:
            print(f'[이미지] {os.path.basename(p)} 건너뜀: {e}')
    return out


if __name__ == '__main__':   # 자체 점검: 크기 그대로, 매번 다른 파일, 눈에 안 보일 만큼만 바뀜
    import tempfile
    from PIL import Image, ImageChops, ImageStat
    d = tempfile.mkdtemp()
    src = Image.radial_gradient('L').resize((900, 600)).convert('RGB')
    src.save(os.path.join(d, '1.jpg'), quality=97); src.save(os.path.join(d, '2.png'))
    a, b = wash_folder(d), wash_folder(d)
    assert a[0][0] != b[0][0] and a[1][0] != b[1][0]
    for (b64, wpt, hpt, fmt), name in zip(a, ('1.jpg', '2.png')):
        out = Image.open(io.BytesIO(base64.b64decode(b64))).convert('RGB')
        diff = ImageStat.Stat(ImageChops.difference(out, src)).mean
        assert out.size == (900, 600) and max(diff) < 4, (name, diff)
        assert wpt == MAX_W_PT and fmt == ('png' if name.endswith('png') else 'jpg')
    flat = Image.new('RGB', (600, 400), (10, 15, 40)); flat.paste((240, 240, 240), (150, 100, 450, 300))
    moved = _shift(flat, random.Random(1))
    assert moved.size == flat.size and ImageStat.Stat(ImageChops.difference(moved, flat)).mean[0] > 0.5
    print('ok', [round(x, 2) for x in diff])
