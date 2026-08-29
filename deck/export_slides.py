"""Export every slide of Pin-Desk-Deck.pptx to PNG via real PowerPoint (COM).

LibreOffice isn't installed on this machine, and the skill's soffice.py wrapper
assumes a Unix-socket shim that doesn't exist on Windows anyway. PowerPoint
itself is installed, so driving it directly via COM is both the path of least
resistance and produces the most faithful render — this is the actual
application judges' own machines would use.
"""

import sys
from pathlib import Path

import win32com.client

pptx_path = Path(sys.argv[1]).resolve()
out_dir = Path(sys.argv[2]).resolve()
out_dir.mkdir(parents=True, exist_ok=True)

app = win32com.client.Dispatch("PowerPoint.Application")
app.Visible = True  # PowerPoint's COM export requires a visible instance

pres = app.Presentations.Open(str(pptx_path), WithWindow=False)
try:
    for i in range(1, pres.Slides.Count + 1):
        out_path = out_dir / f"slide-{i:02d}.png"
        pres.Slides(i).Export(str(out_path), "PNG", 1600, 900)
        print(f"  {out_path}")
finally:
    pres.Close()
    app.Quit()
