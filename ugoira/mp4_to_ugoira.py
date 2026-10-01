#!/usr/bin/env python3
"""mp4 → pixiv うごイラ用 連番画像ZIP 変換ツール

pixiv うごイラ(静止画複数枚アップロード)の制約:
  - PNG または JPEG / 最大150枚 / 1枚8MBまで / 合計30MBまで
  - 全フレームで形式・サイズを統一

この制約内で画質が最大になるように自動で調整する:
  1. 元解像度PNG(無劣化)が収まるならPNG
  2. 収まらなければ JPEG(4:4:4, 最適化ハフマン)で、元解像度のまま品質を二分探索
  3. 最低品質(--min-quality)でも収まらなければ解像度を下げて再探索

出力: 元ファイル名_XXfps.zip(連番画像のみ)と 元ファイル名_XXfps_delays.json(各フレームの表示時間ms)
GPU: デコードに CUDA、--denoise 指定時のノイズ除去に OpenCL を使う(使えなければCPUにフォールバック)
"""
import argparse
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

MAX_FRAMES = 150
MAX_FRAME_BYTES = 8_000_000     # 8MB (1000系で安全側)
MAX_TOTAL_BYTES = 30_000_000    # 30MB (1000系で安全側)
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".gif"}
DENOISE_STRENGTH = {"light": 1.5, "medium": 3.0, "strong": 5.0}
WORKERS = os.cpu_count() or 4


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def has_nvidia():
    return shutil.which("nvidia-smi") is not None and run(["nvidia-smi", "-L"]).returncode == 0


def probe_stream(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,color_space,color_range",
             "-of", "json", str(path)])
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe失敗: {r.stderr.strip()}")
    streams = json.loads(r.stdout).get("streams", [])
    if not streams:
        raise RuntimeError("映像ストリームがない")
    return streams[0]


def probe_frames(path):
    """デコード後の全フレームの (開始時刻秒, 表示時間秒) を返す。ffmpegのselectの n と同じ並び。"""
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "frame=best_effort_timestamp_time,duration_time",
             "-of", "csv=p=0", str(path)])
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe失敗: {r.stderr.strip()}")
    times, durs = [], []
    for line in r.stdout.splitlines():
        parts = line.strip().split(",")
        if not parts or not parts[0]:
            continue
        try:
            t = float(parts[0])
        except ValueError:
            t = times[-1] + (durs[-1] or 0) if times else 0.0
        try:
            d = float(parts[1]) if len(parts) > 1 else None
        except ValueError:
            d = None
        times.append(t)
        durs.append(d)
    if not times:
        raise RuntimeError("フレームが取得できない")
    # 表示時間: 次フレームとの差。最後はduration_timeか平均間隔
    diffs = [b - a for a, b in zip(times, times[1:]) if b > a]
    avg = sum(diffs) / len(diffs) if diffs else 1 / 30
    out = []
    for i, t in enumerate(times):
        if i + 1 < len(times):
            d = times[i + 1] - t
            if d <= 0:
                d = avg
        else:
            d = durs[i] if durs[i] and durs[i] > 0 else avg
        out.append((t, d))
    return out


def choose_frames(frames, max_frames, start, duration, fps):
    """使うフレーム番号と各表示時間(秒)を決める。"""
    t0 = frames[0][0]
    end_all = frames[-1][0] + frames[-1][1]
    seg_start = t0 + (start or 0.0)
    seg_end = min(end_all, seg_start + duration) if duration else end_all
    idx = [i for i, (t, d) in enumerate(frames) if t + d > seg_start and t < seg_end]
    if not idx:
        raise RuntimeError("指定範囲にフレームがない")
    seg_len = seg_end - seg_start

    n = max_frames
    if fps:
        n = min(n, max(1, round(seg_len * fps)))

    if len(idx) <= n:
        # 全フレーム使用: 元のタイミング(可変フレームレート)をそのまま保持
        sample_times = [max(frames[i][0], seg_start) for i in idx]
        picked = idx
    else:
        # 等間隔の時刻でサンプリングし、その時刻に表示されているフレームを採用
        sample_times = [seg_start + k * seg_len / n for k in range(n)]
        # ffprobeの時刻は小数6桁に丸められているので1ms以内は同時刻とみなす
        picked, j = [], 0
        for st in sample_times:
            while j + 1 < len(idx) and frames[idx[j + 1]][0] <= st + 1e-3:
                j += 1
            picked.append(idx[j])

    # 同じフレームが連続したらまとめる
    merged_idx, merged_t = [], []
    for i, st in zip(picked, sample_times):
        if merged_idx and merged_idx[-1] == i:
            continue
        merged_idx.append(i)
        merged_t.append(st)
    bounds = merged_t + [seg_end]
    delays_sec = [b - a for a, b in zip(bounds, bounds[1:])]
    return merged_idx, delays_sec


def to_ms(delays_sec):
    """累積誤差が出ないように丸める(合計時間を元動画に合わせる)。"""
    out, acc, prev = [], 0.0, 0
    for d in delays_sec:
        acc += d * 1000
        cur = round(acc)
        out.append(max(1, cur - prev))
        prev = cur
    return out


def build_filter(stream, indices, denoise):
    # 項を長く連結すると式パーサの再帰上限(約100項)に当たるので、括弧で12項ずつまとめる
    terms = [f"eq(n\\,{i})" for i in indices]
    sel = "+".join("(" + "+".join(terms[j:j + 12]) + ")" for j in range(0, len(terms), 12))
    chain = [f"select='{sel}'"]
    if denoise:
        s = DENOISE_STRENGTH[denoise]
        chain += ["format=yuv420p", "hwupload", f"nlmeans_opencl=s={s}:p=7:r=15", "hwdownload", "format=yuv420p"]
    # 色変換: タグ無しHD素材はBT.709とみなす(ffmpeg既定のBT.601だと色がずれる)
    matrix = "auto"
    if stream.get("color_space") in (None, "", "unknown") and int(stream.get("height", 0)) >= 720:
        matrix = "bt709"
    chain.append(f"scale=in_color_matrix={matrix}:flags=lanczos+accurate_rnd+full_chroma_int+full_chroma_inp")
    chain.append("format=rgb24")
    return ",".join(chain)


def extract(path, stream, indices, outdir, use_cuda, denoise):
    def attempt(cuda, dn, cpu_denoise=False):
        cmd = ["ffmpeg", "-hide_banner", "-v", "error", "-y"]
        if cuda:
            cmd += ["-hwaccel", "cuda"]
        if dn and not cpu_denoise:
            # OpenCLデバイスが複数ある環境(iGPU併載など)ではNVIDIAを明示する
            spec = "opencl=ocl:,device_vendor=NVIDIA Corporation" if use_cuda else "opencl=ocl"
            cmd += ["-init_hw_device", spec, "-filter_hw_device", "ocl"]
        cmd += ["-i", str(path)]
        vf = build_filter(stream, indices, None if cpu_denoise else dn)
        if dn and cpu_denoise:
            vf = vf.replace(",scale=", f",nlmeans=s={DENOISE_STRENGTH[dn]}:p=7:r=15,scale=", 1)
        cmd += ["-vf", vf, "-fps_mode", "passthrough", "-an",
                "-compression_level", "1", "-start_number", "0", str(outdir / "%06d.png")]
        for f in outdir.glob("*.png"):
            f.unlink()
        r = run(cmd)
        got = len(list(outdir.glob("*.png")))
        return r.returncode == 0 and got == len(indices), r.stderr.strip(), got

    tries = []
    for cuda in ([True, False] if use_cuda else [False]):
        if denoise:
            tries.append((cuda, denoise, False, f"{'CUDAデコード' if cuda else 'CPUデコード'} + OpenCLノイズ除去"))
        else:
            tries.append((cuda, None, False, "CUDAデコード" if cuda else "CPUデコード"))
    if denoise:
        tries.append((False, denoise, True, "CPUデコード + CPUノイズ除去"))
    last = ""
    for cuda, dn, cpu_dn, label in tries:
        ok, err, got = attempt(cuda, dn, cpu_dn)
        if ok:
            return label
        last = f"{label}: {err or f'{got}/{len(indices)}枚しか出力されない'}"
        print(f"  [再試行] {last.splitlines()[0] if last else ''}")
    raise RuntimeError(f"フレーム抽出失敗: {last}")


class FrameSet:
    def __init__(self, paths):
        self.paths = paths
        with Image.open(paths[0]) as im:
            self.size = im.size
        # 1.5GB以下ならメモリに保持して再エンコードを速くする
        self.cache = None
        if self.size[0] * self.size[1] * 3 * len(paths) <= 1.5e9:
            self.cache = [self._load(p) for p in paths]
        self._scaled = {}

    @staticmethod
    def _load(p):
        with Image.open(p) as im:
            return im.convert("RGB")

    def images(self, size):
        if size == self.size:
            return self.cache or [self._load(p) for p in self.paths]
        if size in self._scaled:
            return self._scaled[size]
        src = self.cache or [self._load(p) for p in self.paths]
        with ThreadPoolExecutor(WORKERS) as ex:
            out = list(ex.map(lambda im: im.resize(size, Image.LANCZOS), src))
        self._scaled = {size: out}  # 直近1種だけ保持
        return out


def encode_all(images, fmt, quality=None, progressive=False):
    def enc(im):
        buf = io.BytesIO()
        if fmt == "png":
            im.save(buf, "PNG", compress_level=9)
        else:
            im.save(buf, "JPEG", quality=quality, subsampling=0, optimize=True, progressive=progressive)
        return buf.getvalue()
    with ThreadPoolExecutor(WORKERS) as ex:
        return list(ex.map(enc, images))


def fits(datas, frame_limit, total_limit):
    return max(len(d) for d in datas) <= frame_limit and sum(len(d) for d in datas) <= total_limit


def mb(n):
    return f"{n / 1e6:.2f}MB"


def optimize(fs, fmt, min_q, frame_limit, total_limit, progressive):
    """制約内で最高画質になる (形式, サイズ, 品質, データ列) を返す。"""
    w0, h0 = fs.size

    if fmt in ("auto", "png"):
        imgs = fs.images(fs.size)
        # 数枚で見積もってから全体を試す(明らかに無理なら飛ばす)
        step = max(1, len(imgs) // 8)
        est = sum(len(d) for d in encode_all(imgs[::step], "png")) * len(imgs) / len(imgs[::step])
        print(f"  PNG {w0}x{h0} 見積 {mb(est)}")
        if fmt == "png" or est <= total_limit * 1.15:
            datas = encode_all(imgs, "png")
            total = sum(len(d) for d in datas)
            print(f"  PNG {w0}x{h0} 実測 {mb(total)}")
            if fits(datas, frame_limit, total_limit):
                return "png", fs.size, None, datas
        if fmt == "png":
            raise RuntimeError("PNGでは制約内に収まらない(--format jpg か --max-frames を減らす)")

    scale = 1.0
    for _ in range(20):
        size = (max(1, round(w0 * scale)), max(1, round(h0 * scale)))
        imgs = fs.images(size)
        datas = encode_all(imgs, "jpg", min_q, progressive)
        total = sum(len(d) for d in datas)
        print(f"  JPEG {size[0]}x{size[1]} q{min_q} → {mb(total)} (最大1枚 {mb(max(len(d) for d in datas))})")
        if fits(datas, frame_limit, total_limit):
            # 縮小しすぎて容量が余っていれば、収まる範囲で解像度を戻す
            for _ in range(4):
                t = sum(len(d) for d in datas)
                up = min(1.0, scale * min(math.sqrt(total_limit / t),
                                          math.sqrt(frame_limit / max(len(d) for d in datas))) * 0.995)
                up_size = (max(1, round(w0 * up)), max(1, round(h0 * up)))
                if up_size[0] <= size[0] + 2:
                    break
                up_imgs = fs.images(up_size)
                up_datas = encode_all(up_imgs, "jpg", min_q, progressive)
                ok = fits(up_datas, frame_limit, total_limit)
                print(f"  JPEG {up_size[0]}x{up_size[1]} q{min_q} → {mb(sum(len(d) for d in up_datas))} {'OK' if ok else 'NG'}")
                if not ok:
                    imgs = fs.images(size)
                    break
                scale, size, imgs, datas = up, up_size, up_imgs, up_datas
            best = (min_q, datas)
            lo, hi = min_q + 1, 100
            while lo <= hi:
                q = (lo + hi) // 2
                d = encode_all(imgs, "jpg", q, progressive)
                ok = fits(d, frame_limit, total_limit)
                print(f"  JPEG {size[0]}x{size[1]} q{q} → {mb(sum(len(x) for x in d))} {'OK' if ok else 'NG'}")
                if ok:
                    best = (q, d)
                    lo = q + 1
                else:
                    hi = q - 1
            return "jpg", size, best[0], best[1]
        # 容量はほぼ面積比例なので、収まりそうな倍率を推定して縮小
        ratio = min(total_limit / total, frame_limit / max(len(d) for d in datas))
        scale *= min(0.97, math.sqrt(ratio) * 0.98)
        if scale < 0.1:
            break
    raise RuntimeError("制約内に収められない(--max-frames を減らすか --min-quality を下げる)")


def convert(path, args, use_cuda):
    path = Path(path)
    print(f"\n=== {path.name} ===")
    stream = probe_stream(path)
    frames = probe_frames(path)
    total_sec = frames[-1][0] + frames[-1][1] - frames[0][0]
    print(f"  入力: {stream['width']}x{stream['height']} / {len(frames)}フレーム / {total_sec:.2f}秒")

    indices, delays_sec = choose_frames(frames, args.max_frames, args.start, args.duration, args.fps)
    delays = to_ms(delays_sec)
    eff_fps = len(indices) / (sum(delays) / 1000)
    print(f"  採用: {len(indices)}フレーム(実効 {eff_fps:.2f}fps, 合計 {sum(delays) / 1000:.2f}秒)")

    frame_limit = int(MAX_FRAME_BYTES * args.margin)
    total_limit = int(args.max_total_mb * 1e6 * args.margin)

    tmp = Path(tempfile.mkdtemp(prefix="ugoira_"))
    try:
        label = extract(path, stream, indices, tmp, use_cuda, args.denoise)
        paths = sorted(tmp.glob("*.png"))
        print(f"  抽出完了({label})")
        fs = FrameSet(paths)
        fmt, size, q, datas = optimize(fs, args.format, args.min_quality, frame_limit, total_limit, args.progressive)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ext = "png" if fmt == "png" else "jpg"
    outdir = Path(args.outdir) if args.outdir else path.parent
    outdir.mkdir(parents=True, exist_ok=True)
    # pixiv登録時に入力するfpsをファイル名に入れる(例: 動画_15fps.zip, 動画_29.97fps.zip)
    fps_txt = f"{eff_fps:.2f}".rstrip("0").rstrip(".")
    out_stem = f"{path.stem}_{fps_txt}fps"
    zip_path = outdir / f"{out_stem}.zip"
    names = [f"{i:06d}.{ext}" for i in range(len(datas))]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
        for name, d in zip(names, datas):
            z.writestr(name, d)

    meta = {
        "source": path.name,
        "format": ext,
        "width": size[0],
        "height": size[1],
        "jpeg_quality": q,
        "fps": round(eff_fps, 3),
        "total_bytes": sum(len(d) for d in datas),
        "frames": [{"file": n, "delay": d} for n, d in zip(names, delays)],
    }
    json_path = outdir / f"{out_stem}_delays.json"
    json_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    uniq = sorted(set(delays))
    delay_txt = f"全フレーム {uniq[0]}ms" if len(uniq) == 1 else f"{min(delays)}〜{max(delays)}ms(詳細はjson)"
    qtxt = "無劣化PNG" if fmt == "png" else f"JPEG 品質{q} (4:4:4)"
    print(f"  → {zip_path.name}: {len(datas)}枚 / {size[0]}x{size[1]} / {qtxt} / 合計 {mb(meta['total_bytes'])}"
          f" / 最大1枚 {mb(max(len(d) for d in datas))}")
    print(f"  → 表示時間: {delay_txt}  ({json_path.name})")


def collect_inputs(items):
    out = []
    for it in items:
        p = Path(it)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.suffix.lower() in VIDEO_EXTS)
        elif p.exists():
            out.append(p)
        else:
            print(f"見つからない: {it}")
    return out


def main():
    ap = argparse.ArgumentParser(description="mp4 → pixiv うごイラ用 連番画像ZIP(制約内で画質最大化)")
    ap.add_argument("inputs", nargs="+", help="動画ファイルまたはフォルダ(複数可)")
    ap.add_argument("--max-frames", type=int, default=MAX_FRAMES, help="最大枚数(既定150、上限150)")
    ap.add_argument("--fps", type=float, help="間引き後のfps上限(減らすと1枚あたりの画質が上がる)")
    ap.add_argument("--start", type=float, help="開始秒")
    ap.add_argument("--duration", type=float, help="使う長さ(秒)")
    ap.add_argument("--format", choices=["auto", "jpg", "png"], default="auto",
                    help="auto=PNGが収まればPNG、無理ならJPEG")
    ap.add_argument("--min-quality", type=int, default=90,
                    help="JPEG品質の下限。これ未満になるなら解像度を下げる(既定90)")
    ap.add_argument("--denoise", choices=["light", "medium", "strong"],
                    help="元動画の圧縮ノイズをGPUで除去(容量が減り、その分品質を上げられる)")
    ap.add_argument("--progressive", action="store_true", help="プログレッシブJPEG(数%%小さくなる)")
    ap.add_argument("--max-total-mb", type=float, default=30, help="合計容量上限MB(既定30)")
    ap.add_argument("--margin", type=float, default=0.98, help="容量上限に対する安全率(既定0.98)")
    ap.add_argument("--no-gpu", action="store_true", help="CUDAデコードを使わない")
    ap.add_argument("-o", "--outdir", help="出力先フォルダ(既定: 入力と同じ場所)")
    args = ap.parse_args()
    args.max_frames = max(1, min(MAX_FRAMES, args.max_frames))
    args.min_quality = max(1, min(100, args.min_quality))

    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"{tool} が見つからない。ffmpegをインストールしてPATHを通すこと。")
    use_cuda = not args.no_gpu and has_nvidia()

    failed = 0
    for p in collect_inputs(args.inputs):
        try:
            convert(p, args, use_cuda)
        except Exception as e:
            failed += 1
            print(f"  [失敗] {p.name}: {e}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
