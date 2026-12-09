# -*- coding: utf-8 -*-
"""Generate a PPTX describing all KMZ legends (colours + shapes), 1:1 with the
export code. Saved into the pipeline output folder. Professional, no long dashes,
no product name."""
import os, io
import pandas as pd
import radiologs_rca_kmz_export as K
from radiologs_rca_aggregation import load_config
from PIL import Image
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
import logging
log = logging.getLogger("radiologs_rca_kmz_legends")

BLUE = RGBColor(0x1F, 0x4E, 0x79); LBLUE = RGBColor(0x2E, 0x75, 0xB6)
DARK = RGBColor(0x25, 0x25, 0x25); GREY = RGBColor(0x60, 0x7D, 0x8B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


def run_kmz_legends(consolidated_csv, config_path, output_dir):
    cfg = load_config(config_path)
    RL_LTE = cfg['LTE']['RSRP_Low_dBm']; RL_NR = cfg['NR']['RSRP_Low_dBm']
    tmp_icons = os.path.join(output_dir, '_legend_icons')
    os.makedirs(tmp_icons, exist_ok=True)

    prs = Presentation(); prs.slide_width = Inches(13.333); prs.slide_height = Inches(7.5)
    SW, SH = prs.slide_width, prs.slide_height
    icon_cache = {}

    def icon_path(shape, rgb, dot=False):
        key = (shape, rgb, dot)
        if key not in icon_cache:
            png = K.make_icon_png(shape, rgb, center_dot=dot, size=96)
            p = os.path.join(tmp_icons, f"ic_{len(icon_cache):04d}.png")
            with open(p, 'wb') as f:
                f.write(png)
            icon_cache[key] = p
        return icon_cache[key]

    def blank():
        return prs.slides.add_slide(prs.slide_layouts[6])

    def title(s, text, sub=None):
        tb = s.shapes.add_textbox(Inches(0.6), Inches(0.3), Inches(12.1), Inches(0.9))
        p = tb.text_frame.paragraphs[0]; r = p.add_run(); r.text = text
        r.font.size = Pt(26); r.font.bold = True; r.font.color.rgb = BLUE
        ln = s.shapes.add_shape(1, Inches(0.62), Inches(1.08), Inches(2.6), Inches(0.05))
        ln.fill.solid(); ln.fill.fore_color.rgb = LBLUE; ln.line.fill.background()
        if sub:
            tb2 = s.shapes.add_textbox(Inches(0.62), Inches(1.16), Inches(12), Inches(0.4))
            p2 = tb2.text_frame.paragraphs[0]; r2 = p2.add_run(); r2.text = sub
            r2.font.size = Pt(12); r2.font.color.rgb = GREY

    def footer(s):
        tb = s.shapes.add_textbox(Inches(0.6), Inches(7.08), Inches(12.1), Inches(0.3))
        p = tb.text_frame.paragraphs[0]; p.alignment = PP_ALIGN.RIGHT
        r = p.add_run(); r.text = 'Google Earth KMZ legends'; r.font.size = Pt(9); r.font.color.rgb = GREY

    def swatch_row(s, x, y, w, icon, label):
        s.shapes.add_picture(icon, Inches(x), Inches(y), Inches(0.42), Inches(0.42))
        tb = s.shapes.add_textbox(Inches(x + 0.55), Inches(y + 0.02), Inches(w), Inches(0.42))
        p = tb.text_frame.paragraphs[0]; r = p.add_run(); r.text = label
        r.font.size = Pt(13); r.font.color.rgb = DARK

    def scalar_rows(kind, rl=None):
        L = K.LEGEND_RGB
        if kind == 'rsrp':
            return [(L['dark_red'], "RSRP < -120"), (L['red'], f"-120 <= RSRP < {rl} (RSRP_Low)"),
                    (L['orange'], f"{rl} <= RSRP < -100"), (L['yellow'], "-100 <= RSRP < -90"),
                    (L['light_green'], "-90 <= RSRP < -80"), (L['cyan'], "-80 <= RSRP < -70"),
                    (L['blue'], "-70 <= RSRP")]
        if kind == 'rsrq':
            return [(L['dark_red'], "RSRQ < -24"), (L['red'], "-24 <= RSRQ < -20"),
                    (L['orange'], "-20 <= RSRQ < -16"), (L['yellow'], "-16 <= RSRQ < -14"),
                    (L['light_green'], "-14 <= RSRQ < -12"), (L['cyan'], "-12 <= RSRQ < -10"),
                    (L['blue'], "-10 <= RSRQ")]
        if kind == 'sinr':
            return [(L['dark_red'], "SINR < -10"), (L['red'], "-10 <= SINR < -5"),
                    (L['orange'], "-5 <= SINR < 0"), (L['yellow'], "0 <= SINR < 5"),
                    (L['light_green'], "5 <= SINR < 10"), (L['cyan'], "10 <= SINR < 20"),
                    (L['blue'], "20 <= SINR")]
        if kind == 'tx':
            return [(L['dark_red'], "24 < Tx Power"), (L['red'], "22 < Tx Power <= 24"),
                    (L['orange'], "15 < Tx Power <= 22"), (L['yellow'], "5 < Tx Power <= 15"),
                    (L['light_green'], "0 < Tx Power <= 5"), (L['cyan'], "-10 <= Tx Power <= 0"),
                    (L['blue'], "Tx Power < -10")]

    # Title
    s = blank()
    bar = s.shapes.add_shape(1, 0, Inches(2.7), SW, Inches(1.5))
    bar.fill.solid(); bar.fill.fore_color.rgb = BLUE; bar.line.fill.background()
    tf = bar.text_frame; tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    r = p.add_run(); r.text = 'KMZ Map Legends'; r.font.size = Pt(40); r.font.bold = True; r.font.color.rgb = WHITE
    tb = s.shapes.add_textbox(Inches(0.8), Inches(4.4), Inches(11.7), Inches(0.7))
    p = tb.text_frame.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    r = p.add_run(); r.text = 'Colours and shapes used for drive-test measurements in Google Earth'
    r.font.size = Pt(18); r.font.color.rgb = GREY

    # Shapes
    s = blank(); title(s, 'Marker shapes by metric', 'NR layers use the same shape as their LTE counterpart plus a small black centre dot'); footer(s)
    shapes_list = [('square', 'Square', 'EARFCN / NRARFCN, RAN_Configuration'), ('diamond', 'Diamond', 'PCI, L3_Signaling'),
                   ('circle', 'Circle', 'RSRP'), ('triangle', 'Triangle', 'RSRQ'),
                   ('inv_triangle', 'Inverted triangle', 'SINR'), ('pentagon', 'Pentagon', 'UE Tx Power'),
                   ('hexagon', 'Hexagon', 'Event'), ('arrow', 'Arrow', 'Direction of travel')]
    for i, (shp, nm, note) in enumerate(shapes_list):
        col = 0 if i < 4 else 1; yy = 1.5 + (i % 4) * 1.15; xx = 0.8 + col * 6.3
        s.shapes.add_picture(icon_path(shp, (46, 117, 182)), Inches(xx), Inches(yy), Inches(0.6), Inches(0.6))
        tb = s.shapes.add_textbox(Inches(xx + 0.75), Inches(yy), Inches(5.2), Inches(0.7)); tf = tb.text_frame; tf.word_wrap = True
        p = tf.paragraphs[0]; r = p.add_run(); r.text = nm; r.font.size = Pt(15); r.font.bold = True; r.font.color.rgb = DARK
        p2 = tf.add_paragraph(); r2 = p2.add_run(); r2.text = note; r2.font.size = Pt(11); r2.font.color.rgb = GREY
    s.shapes.add_picture(icon_path('circle', (46, 117, 182), dot=True), Inches(0.8), Inches(6.3), Inches(0.5), Inches(0.5))
    tb = s.shapes.add_textbox(Inches(1.4), Inches(6.35), Inches(11), Inches(0.5))
    p = tb.text_frame.paragraphs[0]; r = p.add_run(); r.text = 'Example: NR marker = shape with a black centre dot'
    r.font.size = Pt(12); r.font.color.rgb = GREY

    def scalar_slide(name, kind, note, rl=None, shape='circle'):
        s = blank(); title(s, name, note); footer(s); y = 1.6
        for rgb, txt in scalar_rows(kind, rl):
            swatch_row(s, 1.2, y, 9.5, icon_path(shape, rgb), txt); y += 0.62
    scalar_slide('RSRP legend (LTE and NR)', 'rsrp', f'Circle marker. RSRP_Low from config: LTE={RL_LTE} dBm, NR={RL_NR} dBm', RL_LTE, 'circle')
    scalar_slide('RSRQ legend (LTE and NR)', 'rsrq', 'Triangle marker', shape='triangle')
    scalar_slide('SINR legend (LTE and NR)', 'sinr', 'Inverted triangle marker', shape='inv_triangle')
    scalar_slide('UE Tx Power legend (LTE and NR)', 'tx', 'Pentagon marker', shape='pentagon')

    # Event
    s = blank(); title(s, 'Event legend', 'Hexagon marker. Sub-folders 4G, 5G EN-DC, 5G NR, Other'); footer(s); y = 1.7
    for rgb, txt in [(K.LEGEND_RGB['green'], '4G'), (K.LEGEND_RGB['cyan'], '5G EN-DC'),
                     (K.LEGEND_RGB['blue'], '5G NR'), (K.LEGEND_RGB['grey'], 'Other')]:
        swatch_row(s, 1.2, y, 10, icon_path('hexagon', rgb), txt); y += 0.75
    # L3
    s = blank(); title(s, 'L3_Signaling legend', 'Diamond marker. Sub-folders by layer'); footer(s); y = 1.6
    for rgb, txt in [(K.LEGEND_RGB['yellow'], 'LTE-NAS'), (K.LEGEND_RGB['green'], 'LTE-RRC'),
                     (K.LEGEND_RGB['cyan'], 'NR-NAS'), (K.LEGEND_RGB['blue'], 'NR-RRC'),
                     (K.LEGEND_RGB['purple'], 'SIP'), (K.LEGEND_RGB['grey'], 'Other')]:
        swatch_row(s, 1.2, y, 10, icon_path('diamond', rgb), txt); y += 0.62

    # Categorical: RAN
    df = pd.read_csv(consolidated_csv, low_memory=False)
    exp = K.KmzExporter(df, RL_LTE, RL_NR)
    s = blank(); title(s, 'RAN_Configuration legend', 'Square marker. Unique colour per value'); footer(s); y = 1.7
    for val in sorted(exp.palettes['ran'].keys()):
        swatch_row(s, 1.2, y, 9, icon_path('square', exp.palettes['ran'][val]), val); y += 0.6

    # Full categorical legends: EARFCN, NRARFCN, LTE PCI, NR PCI (one topic per slide, auto-split)
    def full_legend(topic_name, pal, shape, dot, sort_key, label_fn):
        keys = sorted(pal.keys(), key=sort_key)
        # grid params
        cols = 6; rows_per = 9  # 54 per slide
        per = cols * rows_per
        npages = (len(keys) + per - 1) // per
        for pg in range(npages):
            s = blank()
            ttl = topic_name if npages == 1 else f"{topic_name} ({pg+1}/{npages})"
            title(s, f"{topic_name} legend", 'Unique colour per value'); footer(s)
            s.shapes[0].text_frame.paragraphs[0].runs[0].text = f"{ttl} legend"
            chunk = keys[pg*per:(pg+1)*per]
            for i, k in enumerate(chunk):
                c = i % cols; rr = i // cols
                xx = 0.55 + c * 2.05; yy = 1.5 + rr * 0.58
                s.shapes.add_picture(icon_path(shape, pal[k], dot), Inches(xx), Inches(yy), Inches(0.24), Inches(0.24))
                tb = s.shapes.add_textbox(Inches(xx + 0.28), Inches(yy - 0.04), Inches(1.7), Inches(0.5))
                tf = tb.text_frame; tf.word_wrap = True
                p = tf.paragraphs[0]; r = p.add_run(); r.text = label_fn(k); r.font.size = Pt(8); r.font.color.rgb = DARK

    def earfcn_label(k):
        f, b = K.earfcn_to_dl(k)
        vv = k[:-2] if k.endswith('.0') else k
        return f"{vv}  B{b}  {f}MHz" if f is not None else f"{vv}"
    def nrarfcn_label(k):
        f, b = K.nrarfcn_to_dl(k)
        vv = k[:-2] if k.endswith('.0') else k
        return f"{vv}  {b or ''} {f}MHz" if f is not None else f"{vv}"
    def pci_label(k):
        return k[:-2] if k.endswith('.0') else k

    full_legend('EARFCN', exp.palettes['earfcn'], 'square', False, K._earfcn_sort_key, earfcn_label)
    full_legend('NRARFCN', exp.palettes['nrarfcn'], 'square', True, K._nrarfcn_sort_key, nrarfcn_label)
    full_legend('LTE PCI', exp.palettes['pci'], 'diamond', False, K._pci_sort_key, pci_label)
    full_legend('NR PCI', exp.palettes['nrpci'], 'diamond', True, K._pci_sort_key, pci_label)

    # Direction
    s = blank(); title(s, 'Direction of travel', 'Arrow marker, drawn on top of other markers'); footer(s)
    s.shapes.add_picture(icon_path('arrow', (0, 0, 0)), Inches(1.2), Inches(1.8), Inches(0.8), Inches(0.8))
    tb = s.shapes.add_textbox(Inches(2.2), Inches(1.9), Inches(10), Inches(2.2)); tf = tb.text_frame; tf.word_wrap = True
    for line in ['A thin arrow points in the direction the UE is moving.',
                 'It is drawn for the first point and for every eighth point.',
                 'The heading is computed from the current point toward the fourth following point with different coordinates.']:
        p = tf.add_paragraph(); r = p.add_run(); r.text = line; r.font.size = Pt(14); r.font.color.rgb = DARK

    out = os.path.join(output_dir, 'KMZ_Legends.pptx')
    prs.save(out)
    # cleanup icons dir
    try:
        for fn in os.listdir(tmp_icons):
            os.remove(os.path.join(tmp_icons, fn))
        os.rmdir(tmp_icons)
    except OSError:
        pass
    log.info(f"KMZ legends saved: {out} ({len(prs.slides._sldIdLst)} slides)")
    return out


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True); ap.add_argument('--config', default=None)
    ap.add_argument('--output-dir', '-d', required=True)
    a = ap.parse_args()
    base = os.path.dirname(os.path.abspath(__file__))
    run_kmz_legends(a.input, a.config or os.path.join(base, 'radiologs_rca_config.json'), a.output_dir)
