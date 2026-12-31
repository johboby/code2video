"""自定义画面类型示例：注册后即可在 brief/spec/编排 API 里使用。"""
from code2video.plugins import scene
from code2video.renderer_compat import load_font, put


@scene("quote", description="大字引言")
def draw_quote(scene, local, sb):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (sb.width, sb.height), sb.theme.bg)
    d = ImageDraw.Draw(img)
    text = scene.props.get("quote", "")
    font = load_font(int(sb.height * 0.07), mono=False)
    tw = d.textlength(text, font=font)
    put(d, ((sb.width - tw) / 2, sb.height * 0.42), text, font, sb.theme.fg)
    return img
