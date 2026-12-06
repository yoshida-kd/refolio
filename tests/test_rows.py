"""refolio.rows: rows from glyphs on a page with a column rule, and output <-> scan through an affine and a grid."""
import numpy as np

from refolio import rows


def _page(rng, ch=40):
    """Two columns split by a rule; each row: a title, a gap of 4 glyphs, a name. Returns the page and the rows' y."""
    g = np.full((1600, 1400), 255, np.uint8)
    g[100:1500, 699:702] = 0                                     # the rule
    ys = list(range(160, 1400, 2 * ch))
    for y in ys:
        for x0 in (80, 760):
            xs = [x0 + k * (ch + 8) for k in range(3)] + [x0 + (7 + k) * (ch + 8) for k in range(3)]
            for x in xs:
                g[y - ch:y, x:x + ch] = np.minimum(g[y - ch:y, x:x + ch], _glyph(rng, ch))
    return g, ys


def _glyph(rng, s):
    from tests.synth import glyph
    k = glyph(rng, s)
    k[:, s // 2 - 2:s // 2 + 2] = 0                             # one stroke top to bottom: one component, full height
    k[s // 2 - 2:s // 2 + 2, :] = 0
    return k


def test_page_rows_one_per_line_and_never_across_the_rule():
    g, ys = _page(np.random.default_rng(1))
    ch, found = rows.page_rows(g)
    assert 30 <= ch <= 50
    assert len(found) == 2 * len(ys)
    for r in found:
        assert r["box"][2] < 700 or r["box"][0] > 700             # each row on one side of the rule
        assert r["column"] == (0 if r["box"][2] < 700 else 1)
        assert len(r["glyphs"]) == 6                              # title and name in one row
        y = np.polyval(r["baseline"], (r["box"][0] + r["box"][2]) / 2)
        assert min(abs(y - v) for v in ys) <= 2


def test_to_source_affine_and_grid_round_trip():
    row = dict(a=.9, b=.02, c=30, d=-.01, e=.95, f=-12)
    pts = np.array([[100.0, 200.0], [1000.0, 50.0], [640.0, 900.0]])
    assert np.allclose(rows.to_output(rows.to_source(pts, row), row), pts, atol=1e-6)
    s, ny, nx = 32, 40, 30                                        # a smooth curl, like dewarp's grid
    X, Y = np.meshgrid(np.arange(nx) * s, np.arange(ny) * s)
    gx = .9 * X + 20 + 6 * np.sin(Y / 300.0)
    gy = .95 * Y - 10 + 15 * (X / (nx * s)) ** 2
    grid = dict(step=s, x=gx.tolist(), y=gy.tolist())
    src = np.array([[50.0, 60.0], [400.0, 700.0], [900.0, 1200.0], [5.0, 1240.0]])
    out = rows.to_output(src, row, grid)
    assert np.abs(rows.to_source(out, row, grid) - src).max() < .05
