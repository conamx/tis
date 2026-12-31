"""원본 이미지를 글마다 조금씩 다르게 '세탁'해서 OneNote 페이지에 넣을 데이터로 만든다.
가장자리 1~3% 자르기 + 크기·밝기·대비·채도 미세 조정 + 메타데이터 없이 JPEG 재저장 → 파일이 글마다 달라짐."""
import base64
import io
import os
import random

EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif')
MAX_W_PT = 480      # OneNote에 놓을 최대 폭(pt)


def list_images(folder):
    """폴더의 이미지 파일 (파일 이름순: 1.jpg, 2.jpg … 순서가 곧 글 안 순서)"""
    if not folder or not os.path.isdir(folder):
        return []
    return [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.lower().endswith(EXTS)]


def wash(path, rnd=random):
    """→ (base64 JPEG, 폭pt, 높이pt)"""
    from PIL import Image, ImageEnhance
    im = Image.open(path).convert('RGB')
    w, h = im.size
    l, t, r, b = (int(n * rnd.uniform(0.01, 0.03)) for n in (w, h, w, h))
    im = im.crop((l, t, w - r, h - b))
    s = rnd.uniform(0.93, 1.0)
    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    for E in (ImageEnhance.Brightness, ImageEnhance.Contrast, ImageEnhance.Color):
        im = E(im).enhance(rnd.uniform(0.97, 1.03))
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=rnd.randint(88, 94))   # exif 안 넘김 → 메타데이터 없음
    k = min(1.0, MAX_W_PT / im.width)
    return base64.b64encode(buf.getvalue()).decode(), round(im.width * k, 1), round(im.height * k, 1)


def wash_folder(folder):
    out = []
    for p in list_images(folder):
        try:
            out.append(wash(p))
        except Exception as e:
            print(f'[이미지] {os.path.basename(p)} 건너뜀: {e}')
    return out


if __name__ == '__main__':   # 자체 점검: 같은 원본도 매번 다른 파일
    import tempfile
    from PIL import Image
    d = tempfile.mkdtemp()
    Image.new('RGB', (900, 600), (30, 90, 160)).save(os.path.join(d, '1.png'))
    a, b = wash_folder(d) * 1, wash_folder(d)
    assert a[0][0] != b[0][0] and a[0][1] <= MAX_W_PT and base64.b64decode(a[0][0])[:2] == b'\xff\xd8'
    print('ok')
