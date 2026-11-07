import base64,pathlib
d=pathlib.Path(__file__).parent; s=d.parent/'backend/app/static'; b=d.parent/'branding'
h=(d/'page.html').read_text()
h=h.replace('__FONTB__',base64.b64encode((s/'VazirmatnB.ttf').read_bytes()).decode()).replace('__FONT__',base64.b64encode((s/'Vazirmatn.ttf').read_bytes()).decode()).replace('__JS__',(d/'apktool.js').read_text()).replace('__LOGO__',base64.b64encode((b/'viranet-logo-horizontal.png').read_bytes()).decode())
(d.parent/'tools').mkdir(exist_ok=True);(d.parent/'tools/apk-builder.html').write_text(h);print('ok')
