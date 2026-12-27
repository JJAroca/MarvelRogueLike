"""
Estilo común de los personajes. Lo llama process_sprites.py sobre las hojas recién recortadas.

1. Mismo tamaño de píxel: todas las hojas bajan a 3/4 (celdas 64→48 y 96→72).
2. Mismo rango de luces: cada HOJA se ajusta entera, para que no parpadee entre frames.
3. Una sola paleta de 64 colores para todos (calculada en Lab a partir de todas las hojas).
4. Contorno oscuro de 1 px.
Las hojas ya tratadas llevan "styled" en el manifest y no se vuelven a tocar.
"""
import numpy as np
from PIL import Image
from scipy import ndimage as nd
from scipy.cluster.vq import kmeans2
from scipy.spatial import cKDTree

NUM, DEN = 3, 4
COLORS = 64
OUTLINE = (16, 12, 24)
LUMA = np.array([0.30, 0.59, 0.11])
# Hojas con restos del recorte. bits: piezas grises sueltas; stuck: también las pegadas al cuerpo
# (solo personajes sin gris propio); lines: líneas de suelo y separadores.
CLEAN = {
    'ironman': ('bits', 'stuck'), 'ghost-rider-blue': ('bits', 'stuck'), 'ghost-rider-normal': ('bits', 'stuck'),
    'banner': ('bits',), 'mini-ultron': ('bits',), 'kamikaze': ('bits',),
    'thief': ('bits', 'lines'), 'thug': ('bits', 'lines'), 'carnage': ('lines',), 'spider2099': ('lines',),
}


def to_lab(rgb):
    c = np.asarray(rgb, float) / 255
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    xyz = c @ np.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192], [0.1805, 0.0722, 0.9505]])
    f = np.cbrt(xyz / [0.9505, 1.0, 1.089] + 1e-6)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def cells(shape, cell):
    for y in range(0, shape[0], cell):
        for x in range(0, shape[1], cell):
            yield slice(y, y + cell), slice(x, x + cell)


def clean(a, cell, modes):
    """Borra restos del recorte en cada celda (modifica a)."""
    full = np.ones((3, 3))
    for sl in cells(a.shape, cell):
        c = a[sl]
        op = c[..., 3] > 100
        if not op.any():
            continue
        spread = np.ptp(c[..., :3].astype(int), axis=2)
        lum = c[..., :3] @ LUMA
        if 'stuck' in modes:
            lab, n = nd.label(op & (spread < 16) & (lum > 105) & (lum < 225))
            edge = nd.binary_dilation(~op)
            for i in range(1, n + 1):
                m = lab == i
                if m.sum() >= 10 and (m & edge).sum() >= m.sum() * 0.3:
                    c[nd.binary_dilation(m, full) & (spread < 30)] = 0
            op = c[..., 3] > 100
        if 'lines' in modes:
            # Trazos de 1-3 px de alto pegados a los pies: no sobreviven a una apertura vertical.
            keep = nd.binary_dilation(nd.binary_opening(op, np.ones((4, 1))), full)
            low = np.zeros_like(op)
            low[int(cell * 0.86):] = True
            c[low & ~keep] = 0
            op = c[..., 3] > 100
        lab, n = nd.label(op, full)
        if n < 2:
            continue
        size = nd.sum(op, lab, range(1, n + 1))
        for i, box in enumerate(nd.find_objects(lab), 1):
            m = lab == i
            bh, bw = box[0].stop - box[0].start, box[1].stop - box[1].start
            flat = bh <= 5 and bw >= 3 * bh
            gray = size[i - 1] < size.max() * 0.2 and np.median(spread[m]) < 26
            if ('bits' in modes and gray) or ('lines' in modes and flat):
                c[m] = 0


def shrink(a):
    """Reduce por área con alfa premultiplicado (los bordes no se ensucian)."""
    h, w = a.shape[0] * NUM // DEN, a.shape[1] * NUM // DEN
    al = a[..., 3].astype(np.float32) / 255
    ch = [a[..., i] * al for i in range(3)] + [al]
    r = [np.asarray(Image.fromarray(c.astype(np.float32)).resize((w, h), Image.BOX)) for c in ch]
    return np.stack(r[:3], -1) / np.maximum(r[3], 1e-3)[..., None], r[3] > 0.42


def level(rgb, mask):
    """Acerca sombras y luces a un rango común: sube lo apagado sin quemar lo que ya contrasta."""
    lum = rgb @ LUMA
    lo, hi = np.percentile(lum[mask], [4, 96])
    gain = float(np.clip(165 / max(hi - lo, 1), 0.95, 1.45))
    new = (lum - lo) * gain + min(lo, 26)
    new = np.where(new > 185, 185 + (new - 185) * 0.55, new)
    return np.clip(rgb * (new / np.maximum(lum, 6))[..., None].clip(0, 2.2), 0, 255)


def outline(rgb, mask, cell):
    out = np.zeros(mask.shape + (4,), np.uint8)
    out[mask, :3] = rgb[mask]
    out[mask, 3] = 255
    for sl in cells(mask.shape, cell):      # por celda: el contorno no pasa al frame vecino
        m = mask[sl]
        out[sl][nd.binary_dilation(m) & ~m] = OUTLINE + (255,)
    return out


def unify(out_dir, sprites):
    todo = {}
    for name, e in sprites.items():
        if e.get('styled'):
            continue
        a = np.array(Image.open(out_dir / e['file']).convert('RGBA'))
        if name in CLEAN:
            clean(a, e['cell'], CLEAN[name])
        rgb, mask = shrink(a)
        todo[name] = (level(rgb, mask), mask)
    if not todo:
        return
    rng = np.random.default_rng(7)
    sample = np.concatenate([rgb[m][rng.integers(0, m.sum(), 1500)] for rgb, m in todo.values()])
    centers, lab = kmeans2(to_lab(sample), COLORS, minit='++', seed=7, iter=25)
    pal = np.array([sample[lab == i].mean(0) for i in range(COLORS) if (lab == i).any()]).round().astype(np.uint8)
    tree = cKDTree(to_lab(pal))
    for name, (rgb, mask) in todo.items():
        e = sprites[name]
        q = np.zeros(rgb.shape, np.uint8)
        q[mask] = pal[tree.query(to_lab(rgb[mask]))[1]]
        e['big'] = e['cell'] == 96
        e['cell'] = e['cell'] * NUM // DEN
        e['styled'] = True
        Image.fromarray(outline(q, mask, e['cell'])).save(out_dir / e['file'], optimize=True)
    print(f'  estilo común: {len(todo)} hojas, {len(pal)} colores')
