"""Bikin deck_viewer.html (STL ditanam base64) dari viewer_template.html.

Jalankan dari mana saja: python3 hardware/viewer/build_viewer.py
Model dibaca dari ../chassis/. Regenerate STL dulu lewat chassis/deck_model.py
kalau ukuran diubah.
"""
import base64, pathlib

here = pathlib.Path(__file__).parent
chassis = here.parent / "chassis"
t = (here / "viewer_template.html").read_text()
for tok, f in (("__CHASSIS_B64__", "deck_chassis.stl"), ("__LID_B64__", "deck_lid.stl")):
    t = t.replace(tok, base64.b64encode((chassis / f).read_bytes()).decode())
(here / "deck_viewer.html").write_text(t)
print("ok", len(t), "bytes")
