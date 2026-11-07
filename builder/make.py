import base64, os, pathlib
d = pathlib.Path(__file__).parent
s = d.parent / "backend/app/static"
b = d.parent / "branding"
h = (d / "page.html").read_text()
apk = os.environ.get("VIRANET_TEMPLATE_APK")
blob = base64.b64encode(pathlib.Path(apk).read_bytes()).decode() if apk else ""
h = (h.replace("__FONTB__", base64.b64encode((s / "VazirmatnB.ttf").read_bytes()).decode())
      .replace("__FONT__", base64.b64encode((s / "Vazirmatn.ttf").read_bytes()).decode())
      .replace("__JS__", (d / "apktool.js").read_text())
      .replace("__LOGO__", base64.b64encode((b / "viranet-logo-horizontal.png").read_bytes()).decode())
      .replace("__EMBED__", "1" if blob else "0")
      .replace("__APK__", blob))
out = pathlib.Path(os.environ["VIRANET_BUILDER_OUT"]) if os.environ.get("VIRANET_BUILDER_OUT") else d.parent / "tools" / "apk-builder.html"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(h)
print("wrote", out, "embedded", bool(blob), "bytes", out.stat().st_size)
