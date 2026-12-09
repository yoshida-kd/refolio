"""The paper-grain denoising (OpenCV's fastNlMeansDenoising, grey and colour) on the GPU through WebGPU (wgpu: Vulkan, Metal or
DX12, so NVIDIA, AMD, Intel and Apple alike). Optional: `pip install refolio[gpu]`; without it, or without a GPU,
everything stays on the CPU.

The shader is OpenCV's algorithm: reflect-101 border, weight exp(-mean squared patch distance / h^2), weights under
0.001 dropped, result rounded. OpenCV keeps the weights in an integer table, so a pixel can differ by 1 level (12-08,
METI 2009 600 dpi spread: 0.2% of the pixels with h 12 5/7, 0.02% with h 35 7/15; never by more).
Time on that spread (RTX 4090): h 12 5/7 1.73 -> 0.23 s, h 35 7/15 7.39 -> 0.43 s.

Use is switched on for this process and the processes it starts by REFOLIO_GPU=1 (book.process_pdf sets it)."""
import os

import numpy as np

TILE = 16
APRON = 10                         # >= search/2 + template/2: 15/2 + 7/2 (templates up to 7: RW in the shader)
STRIP = 1024                       # rows per dispatch: memory stays small, and no dispatch runs long (Windows resets
                                   # a GPU busy for more than 2 s)

SHADER = """
// c: channels per pixel, 1 (grey, or the L of Lab) or 2 (the ab of Lab), stored as bytes one after the other
struct P { w: u32, h: u32, t: i32, s: i32, inv_h2: f32, y0: u32, rows: u32, stride: u32, c: u32, p0: u32, p1: u32,
           p2: u32 };   // stride: pixels per row, padded so that a row is whole words
@group(0) @binding(0) var<uniform> p: P;
@group(0) @binding(1) var<storage, read> src: array<u32>;       // the whole image, 4 bytes to a word
@group(0) @binding(2) var<storage, read_write> dst: array<u32>;  // the strip's rows, 4 bytes to a word

const TS: i32 = 16;
const AP: i32 = 10;
const SW: i32 = TS + 2 * AP;
var<workgroup> tile: array<f32, 2592>;     // SW * SW * 2
var<workgroup> res: array<u32, 512>;       // TS * TS * 2
const RW: i32 = 22;                        // TS + template - 1 for templates up to 7
var<workgroup> ev: array<f32, 484>;        // RW * RW
var<workgroup> hv: array<f32, 352>;        // RW * TS

fn refl(i: i32, n: i32) -> i32 {           // reflect-101, as cv::BORDER_DEFAULT
    var j = i;
    if (j < 0) { j = -j; }
    if (j >= n) { j = 2 * n - 2 - j; }
    return clamp(j, 0, n - 1);
}
fn byte(i: u32) -> f32 {
    return f32((src[i >> 2u] >> ((i & 3u) * 8u)) & 255u);
}

@compute @workgroup_size(16, 16)
fn main(@builtin(local_invocation_id) lid: vec3<u32>, @builtin(workgroup_id) wid: vec3<u32>) {
    let c = i32(p.c);
    let ox = i32(wid.x) * TS - AP;
    let oy = i32(p.y0) + i32(wid.y) * TS - AP;
    let li = i32(lid.y) * TS + i32(lid.x);
    for (var k = li; k < SW * SW; k += TS * TS) {
        let x = refl(ox + k % SW, i32(p.w));
        let y = refl(oy + k / SW, i32(p.h));
        let i = (u32(y) * p.stride + u32(x)) * p.c;
        for (var ch = 0; ch < c; ch++) {
            tile[k * c + ch] = byte(i + u32(ch));
        }
    }
    workgroupBarrier();
    let tr = p.t / 2;
    let sr = p.s / 2;
    let rw = TS + 2 * tr;                    // the patch distances of the tile's pixels need these E values
    let n = f32(p.t * p.t * c);              // OpenCV: the distance is a mean over the patch and the channels
    let lx = i32(lid.x);
    let ly = i32(lid.y);
    var num0 = 0.0;
    var num1 = 0.0;
    var den = 0.0;
    for (var dy = -sr; dy <= sr; dy++) {
        for (var dx = -sr; dx <= sr; dx++) {
            // E: squared difference between the image and the image moved by (dx, dy), summed over the channels
            for (var k = li; k < rw * rw; k += TS * TS) {
                let ry = k / rw;
                let rx = k % rw;
                let q0 = ((AP - tr + ry) * SW + AP - tr + rx) * c;
                let q1 = ((AP - tr + ry + dy) * SW + AP - tr + rx + dx) * c;
                var e = 0.0;
                for (var ch = 0; ch < c; ch++) {
                    let a = tile[q0 + ch] - tile[q1 + ch];
                    e += a * a;
                }
                ev[ry * RW + rx] = e;
            }
            workgroupBarrier();
            // the patch sums, along the rows, then down the columns (whole numbers in f32: exact, so the same
            // distances as summing the patch pixel by pixel)
            for (var k = li; k < rw * TS; k += TS * TS) {
                let ry = k / TS;
                let rx = k % TS;
                var h = 0.0;
                for (var j = 0; j < p.t; j++) {
                    h += ev[ry * RW + rx + j];
                }
                hv[ry * TS + rx] = h;
            }
            workgroupBarrier();
            var d = 0.0;
            for (var j = 0; j < p.t; j++) {
                d += hv[(ly + j) * TS + lx];
            }
            var wt = exp(-d / n * p.inv_h2);
            if (wt < 0.001) { wt = 0.0; }
            let q = ((ly + AP + dy) * SW + lx + AP + dx) * c;
            num0 += wt * tile[q];
            if (c == 2) { num1 += wt * tile[q + 1]; }
            den += wt;
            workgroupBarrier();               // ev / hv are written again for the next offset
        }
    }
    res[li * c] = u32(clamp(round(num0 / den), 0.0, 255.0));
    if (c == 2) { res[li * c + 1] = u32(clamp(round(num1 / den), 0.0, 255.0)); }
    workgroupBarrier();
    // a word holds 4 / c neighbouring pixels of a row: written by the first of them (stride * c is whole words)
    let x = i32(wid.x) * TS + i32(lid.x);
    let y = i32(wid.y) * TS + i32(lid.y);
    let per = 4 / c;
    if (i32(lid.x) % per == 0 && x < i32(p.stride) && u32(y) < p.rows) {
        let b = li * c;
        let word = res[b] | (res[b + 1] << 8u) | (res[b + 2] << 16u) | (res[b + 3] << 24u);
        dst[((u32(y) * p.stride + u32(x)) * p.c) >> 2u] = word;
    }
}
"""

_dev = None          # (device, pipeline), or False when there is no usable GPU


def _device():
    global _dev
    if _dev is None:
        _dev = False
        try:
            import wgpu
            a = wgpu.gpu.request_adapter_sync(power_preference="high-performance")
            # a software adapter (llvmpipe, WARP, SwiftShader) is slower than OpenCV on the CPU
            if a is not None and a.info.get("adapter_type", "").lower() not in ("cpu", "cpu-adapter"):
                d = a.request_device_sync()
                pipe = d.create_compute_pipeline(layout="auto", compute={
                    "module": d.create_shader_module(code=SHADER), "entry_point": "main"})
                _dev = (d, pipe, a.info.get("device", ""))
        except Exception:      # no wgpu, no driver, no adapter: the CPU it is
            _dev = False
    return _dev


def available():
    """The GPU's name when the denoising can run on it, else None."""
    d = _device()
    return d[2] or "GPU" if d else None


def enabled():
    return os.environ.get("REFOLIO_GPU") == "1" and bool(_device())


def nlm(img, h, template=7, search=21):
    """cv2.fastNlMeansDenoising(img, None, h, template, search) on the GPU: uint8, one channel (H, W) or two
    (H, W, 2). search/2 + template/2 must be at most APRON."""
    import wgpu
    c = 1 if img.ndim == 2 else img.shape[2]
    assert c in (1, 2) and template <= 7 and search // 2 + template // 2 <= APRON
    dev, pipe, _ = _device()
    H, W = img.shape[:2]
    per = 4 // c
    Wp = W + (-W % per)                                   # rows padded to whole words (the pad is not read)
    a = img if Wp == W else np.pad(img, ((0, 0), (0, Wp - W)) + (((0, 0),) if c > 1 else ()))
    sb = dev.create_buffer_with_data(data=np.ascontiguousarray(a, np.uint8).tobytes(), usage=wgpu.BufferUsage.STORAGE)
    rows = min(STRIP, H)
    db = dev.create_buffer(size=rows * Wp * c, usage=wgpu.BufferUsage.STORAGE | wgpu.BufferUsage.COPY_SRC)
    out = np.empty((H, Wp * c), np.uint8)
    for y0 in range(0, H, STRIP):
        n = min(STRIP, H - y0)
        u = np.array([W, H, template, search], np.int32).tobytes() + np.float32(1 / (h * h)).tobytes() \
            + np.array([y0, n, Wp, c, 0, 0, 0], np.uint32).tobytes()
        ub = dev.create_buffer_with_data(data=u, usage=wgpu.BufferUsage.UNIFORM)
        bg = dev.create_bind_group(layout=pipe.get_bind_group_layout(0), entries=[
            {"binding": 0, "resource": {"buffer": ub}}, {"binding": 1, "resource": {"buffer": sb}},
            {"binding": 2, "resource": {"buffer": db}}])
        enc = dev.create_command_encoder()
        cp = enc.begin_compute_pass()
        cp.set_pipeline(pipe)
        cp.set_bind_group(0, bg)
        cp.dispatch_workgroups(-(-Wp // TILE), -(-n // TILE))
        cp.end()
        dev.queue.submit([enc.finish()])
        out[y0:y0 + n] = np.frombuffer(dev.queue.read_buffer(db, size=n * Wp * c), np.uint8).reshape(n, Wp * c)
    out = out.reshape(H, Wp, c)[:, :W]
    return out[..., 0] if c == 1 else out


def nlm_colour(bgr, h, h_colour, template=7, search=21):
    """cv2.fastNlMeansDenoisingColored on the GPU: as OpenCV does it, the page in Lab (from linear BGR), L denoised
    with h and ab (together) with h_colour, and back (the same split on the CPU gives OpenCV's pixels exactly)."""
    import cv2
    lab = cv2.cvtColor(bgr, cv2.COLOR_LBGR2Lab)
    lab = np.dstack([nlm(np.ascontiguousarray(lab[..., 0]), h, template, search),
                     nlm(np.ascontiguousarray(lab[..., 1:]), h_colour, template, search)])
    return cv2.cvtColor(lab, cv2.COLOR_Lab2LBGR)
