"""Build deck_viewer.html (STL files embedded as base64) from viewer_template.html.

Run from anywhere: python3 hardware/viewer/build_viewer.py
The models are read from ../chassis/. If you change dimensions, regenerate the
STL files with chassis/deck_model.py first.
"""
import base64, pathlib

here = pathlib.Path(__file__).parent
chassis = here.parent / "chassis"
t = (here / "viewer_template.html").read_text()
for tok, f in (("__CHASSIS_B64__", "deck_chassis.stl"), ("__LID_B64__", "deck_lid.stl")):
    t = t.replace(tok, base64.b64encode((chassis / f).read_bytes()).decode())
(here / "deck_viewer.html").write_text(t)
print("ok", len(t), "bytes")
