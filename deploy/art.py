"""Optional public card art. Keep all downloaded items local."""
from pathlib import Path
import json, io, urllib.request
from PIL import Image
from hashlib import sha256
root=Path(__file__).resolve().parents[1]
url='https://cdn.poe2db.tw/image/Art/2DItems/Armours/BodyArmours/Uniques/Irongrasp.webp'
path=root/'poe-knowledge/icons/poe2/unique/irongrasp.webp'
import sys
if len(sys.argv)>1:
    if path.exists():raise FileExistsError(path)
    with Image.open(sys.argv[1]) as image:
        if max(image.size)>4096:raise ValueError('Oversized image')
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as f:image.convert('RGBA').save(f,'WEBP',lossless=True)
    url='local-import'
if not path.exists():
    with urllib.request.urlopen(url,timeout=45) as response:
        if not response.url.startswith('https://cdn.poe2db.tw/'):raise ValueError(response.url)
        data=response.read(8388609)
    if len(data)>8388608:raise ValueError('Oversized image')
    with Image.open(io.BytesIO(data)) as img:
        if img.format!='WEBP' or max(img.size)>4096:raise ValueError(img.format)
        img.load()
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as file:file.write(data)
print(json.dumps({'url':url,'game':'poe2','path':str(path.relative_to(root)),'sha256':sha256(path.read_bytes()).hexdigest()}))
