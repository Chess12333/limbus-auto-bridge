"""模板匹配：纯 numpy 的归一化互相关（FFT 加速 + 帧级缓存）。

用法：
    fr = Frame(img, scale=0.4)
    score, box = fr.find(tpl_img, 0.86)     # box 是原图坐标
"""
from __future__ import annotations

import os

import numpy as np
from PIL import Image


def to_gray(img) -> np.ndarray:
    if isinstance(img, np.ndarray):
        arr = img
        if arr.ndim == 3:
            arr = arr[:, :, :3].mean(axis=2)
        return arr.astype(np.float32)
    return np.asarray(img.convert("L"), dtype=np.float32)


def _resize_gray(g: np.ndarray, scale: float) -> np.ndarray:
    if scale >= 0.999:
        return g
    h = max(1, int(round(g.shape[0] * scale)))
    w = max(1, int(round(g.shape[1] * scale)))
    im = Image.fromarray(np.clip(g, 0, 255).astype(np.uint8)).resize((w, h), Image.BILINEAR)
    return np.asarray(im, dtype=np.float32)


class Frame:
    """一帧画面 + 匹配缓存。同一帧上匹配多个模板时只算一次 FFT。"""

    def __init__(self, img, scale=1.0):
        self.img = img
        self.scale = scale
        g = to_gray(img)
        self.g = _resize_gray(g, scale)
        self.g2 = self.g * self.g
        self._cache = {}

    def _spectra(self, shape):
        key = shape
        if key not in self._cache:
            self._cache[key] = (
                np.fft.rfft2(self.g, s=shape),
                np.fft.rfft2(self.g2, s=shape),
            )
        return self._cache[key]

    def find(self, tpl, threshold=0.86):
        t = _resize_gray(to_gray(tpl), self.scale)
        H, W = self.g.shape
        h, w = t.shape
        if h > H or w > W:
            return 0.0, None
        shape = (H + h - 1, W + w - 1)
        Fg, Fg2 = self._spectra(shape)

        tz = t - t.mean()
        tnorm = float(np.sqrt((tz * tz).sum()))
        if tnorm < 1e-6:
            return 0.0, None
        ones = np.ones((h, w), dtype=np.float32)

        def corr(spec, ker):
            out = np.fft.irfft2(spec * np.fft.rfft2(ker[::-1, ::-1], s=shape), s=shape)
            return out[h - 1 : H, w - 1 : W]

        num = corr(Fg, tz)
        s1 = corr(Fg, ones)
        s2 = corr(Fg2, ones)
        n = float(h * w)
        var = np.maximum(s2 - s1 * s1 / n, 1e-3)
        ncc = np.clip(num / (np.sqrt(var) * tnorm), -1.0, 1.0)

        yy, xx = np.unravel_index(int(np.argmax(ncc)), ncc.shape)
        score = float(ncc[yy, xx])
        if score < threshold:
            return score, None
        inv = 1.0 / self.scale
        return score, (int(xx * inv), int(yy * inv), int(tpl.width), int(tpl.height))

    def find_all(self, tpl, threshold=0.86, max_hits=8, min_dist=20):
        t = _resize_gray(to_gray(tpl), self.scale)
        H, W = self.g.shape
        h, w = t.shape
        if h > H or w > W:
            return []
        shape = (H + h - 1, W + w - 1)
        Fg, Fg2 = self._spectra(shape)
        tz = t - t.mean()
        tnorm = float(np.sqrt((tz * tz).sum()))
        if tnorm < 1e-6:
            return []
        ones = np.ones((h, w), dtype=np.float32)

        def corr(spec, ker):
            out = np.fft.irfft2(spec * np.fft.rfft2(ker[::-1, ::-1], s=shape), s=shape)
            return out[h - 1 : H, w - 1 : W]

        num = corr(Fg, tz)
        s1 = corr(Fg, ones)
        s2 = corr(Fg2, ones)
        n = float(h * w)
        var = np.maximum(s2 - s1 * s1 / n, 1e-3)
        ncc = np.clip(num / (np.sqrt(var) * tnorm), -1.0, 1.0)

        inv = 1.0 / self.scale
        hits = []
        work = ncc.copy()
        for _ in range(max_hits):
            idx = int(np.argmax(work))
            yy, xx = divmod(idx, work.shape[1])
            sc = float(work[yy, xx])
            if sc < threshold:
                break
            hits.append((sc, (int(xx * inv), int(yy * inv), int(tpl.width), int(tpl.height))))
            work[max(0, yy - min_dist) : yy + min_dist, max(0, xx - min_dist) : xx + min_dist] = -1.0
        return hits


def match(img, tpl, threshold=0.86, scale=1.0):
    return Frame(img, scale).find(tpl, threshold)


def match_all(img, tpl, threshold=0.86, max_hits=8, min_dist=20):
    return Frame(img, 1.0).find_all(tpl, threshold, max_hits, min_dist)


class TemplateSet:
    def __init__(self, directory: str):
        self.dir = directory
        self._cache = {}

    def names(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(f for f in os.listdir(self.dir) if f.lower().endswith(".png"))

    def get(self, name: str):
        if name not in self._cache:
            path = os.path.join(self.dir, name)
            self._cache[name] = Image.open(path).convert("RGB") if os.path.exists(path) else None
        return self._cache[name]

    def find(self, frame: Frame, name: str, threshold=0.86):
        tpl = self.get(name)
        if tpl is None:
            return 0.0, None
        return frame.find(tpl, threshold)


def crop(img, box):
    x, y, w, h = box
    return img.crop((x, y, x + w, y + h))
