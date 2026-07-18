import io
import os
import json
import base64
import random
import urllib.request
from PIL import Image, ImageDraw, ImageFont, ImageOps

# ---------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------

def get_text_width(draw, text, font):
    """Fallback text width calculation to support different PIL versions."""
    if hasattr(draw, 'textlength'):
        return draw.textlength(text, font=font)
    else:
        return draw.textbbox((0, 0), text, font=font)[2]

def get_user_color(user_id):
    """Assigns standard Telegram colors based on User ID."""
    colors = ["#e17076", "#efa666", "#a695e7", "#7bc862", "#6ec9cb", "#65aadd", "#ee7aae"]
    if isinstance(user_id, int):
        return colors[user_id % 7]
    return colors[0]

def create_gradient_bg(width, height, c1, c2):
    """Creates a diagonal gradient background."""
    base = Image.new('RGBA', (width, height), c1)
    top = Image.new('RGBA', (width, height), c2)
    mask = Image.new('L', (width, height))
    mask_data = [int(255 * ((x + y) / (width + height))) for y in range(height) for x in range(width)]
    mask.putdata(mask_data)
    base.paste(top, (0, 0), mask)
    return base

def get_background(bg_str, width, height):
    """Parses Quote-API compatible backgrounds."""
    if not bg_str:
        bg_str = "#1a1a1a"
        
    if bg_str == "random":
        colors = ["#f2789f", "#f9b282", "#f1a85b", "#6fcb9f", "#5fa4e6", "#9077e5"]
        bg_str = random.choice(colors)

    if bg_str.startswith("//"):
        bg_str = bg_str[2:]
        
    if "/" in bg_str:
        c1, c2 = bg_str.split("/", 1)
        try:
            return create_gradient_bg(width, height, c1, c2)
        except:
            return Image.new("RGBA", (width, height), "#1a1a1a")
            
    try:
        return Image.new("RGBA", (width, height), bg_str)
    except:
        return Image.new("RGBA", (width, height), "#1a1a1a")


# ---------------------------------------------------------
# Core Quote API Port
# ---------------------------------------------------------

class PythonQuoteAPI:
    def __init__(self):
        self.font_paths = {}
        self.emoji_cache = {}
        self.setup_fonts()

    def setup_fonts(self):
        """Downloads Roboto TrueType files directly via raw githubusercontent."""
        
        # Using a highly-stable open-source repository that hosts the raw TTF files 
        urls = {
            'regular': "https://raw.githubusercontent.com/openmaptiles/fonts/master/roboto/Roboto-Regular.ttf",
            'bold': "https://raw.githubusercontent.com/openmaptiles/fonts/master/roboto/Roboto-Medium.ttf"
        }
        
        for name, url in urls.items():
            filename = f"font_{name}.ttf"
            if not os.path.exists(filename):
                print(f"Downloading Roboto {name} font...")
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req) as res:
                        with open(filename, 'wb') as f:
                            f.write(res.read())
                except Exception as e:
                    print(f"Failed downloading font {name}: {e}")
                    
            self.font_paths[name] = filename if os.path.exists(filename) else None

    def get_font(self, style='regular', size=16):
        path = self.font_paths.get(style)
        if path:
            return ImageFont.truetype(path, size)
        return ImageFont.load_default()

    # --- Emoji Pipeline (Fixes PIL's native emoji struggles) ---
    def is_emoji(self, char):
        c = ord(char)
        return (0x203C <= c <= 0x3299) or (0x1F000 <= c <= 0x1FAFF)

    def tokenize_text(self, text):
        tokens = []
        current_text = ""
        for char in text:
            if self.is_emoji(char):
                if current_text:
                    tokens.append(("text", current_text))
                    current_text = ""
                tokens.append(("emoji", char))
            else:
                current_text += char
        if current_text:
            tokens.append(("text", current_text))
        return tokens

    def get_emoji_img(self, char, size):
        if char in self.emoji_cache:
            return self.emoji_cache[char].resize((size, size), Image.Resampling.LANCZOS)
        
        hex_code = hex(ord(char))[2:]
        url = f"https://cdnjs.cloudflare.com/ajax/libs/twemoji/14.0.2/72x72/{hex_code}.png"
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=2) as res:
                img = Image.open(io.BytesIO(res.read())).convert("RGBA")
                self.emoji_cache[char] = img
                return img.resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            return None

    def measure_word(self, word, font, draw_obj):
        emoji_size = int(font.size * 1.1)
        width = 0
        tokens = self.tokenize_text(word)
        for t_type, t_val in tokens:
            if t_type == "text":
                width += get_text_width(draw_obj, t_val, font)
            else:
                width += emoji_size
        return width

    def get_text_lines_with_emojis(self, text, font, max_width, draw):
        lines = []
        for paragraph in text.split('\n'):
            if not paragraph:
                lines.append("")
                continue
                
            words = paragraph.split(' ')
            current_line = []
            current_width = 0
            space_width = get_text_width(draw, " ", font)
            
            for word in words:
                w_width = self.measure_word(word, font, draw)
                if current_width + (space_width if current_line else 0) + w_width <= max_width:
                    if current_line:
                        current_width += space_width
                    current_line.append(word)
                    current_width += w_width
                else:
                    if current_line:
                        lines.append(" ".join(current_line))
                    current_line = [word]
                    current_width = w_width
                    
            if current_line:
                lines.append(" ".join(current_line))
                
        return lines

    def draw_line_with_emojis(self, draw_obj, base_img, x, y, line, font, fill):
        emoji_size = int(font.size * 1.1)
        tokens = self.tokenize_text(line)
        cur_x = x
        for t_type, t_val in tokens:
            if t_type == "text":
                draw_obj.text((cur_x, y), t_val, font=font, fill=fill)
                cur_x += get_text_width(draw_obj, t_val, font)
            else:
                e_img = self.get_emoji_img(t_val, emoji_size)
                if e_img:
                    base_img.paste(e_img, (int(cur_x), int(y + font.size * 0.1)), e_img) 
                else:
                    draw_obj.text((cur_x, y), t_val, font=font, fill=fill)
                cur_x += emoji_size

    # --- Avatar Processing ---
    def get_circle_avatar(self, url_or_base64, size, name, bg_color, font):
        fallback = True
        img = None
        
        if url_or_base64:
            try:
                if url_or_base64.startswith("http"):
                    req = urllib.request.Request(url_or_base64, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=3) as res:
                        img = Image.open(io.BytesIO(res.read())).convert("RGBA")
                        fallback = False
                elif url_or_base64.startswith("data:image"):
                    data = url_or_base64.split(",")[1]
                    img = Image.open(io.BytesIO(base64.b64decode(data))).convert("RGBA")
                    fallback = False
            except Exception:
                pass
                
        if fallback or img is None:
            img = Image.new("RGBA", (size, size), (0,0,0,0))
            draw = ImageDraw.Draw(img)
            draw.ellipse((0, 0, size, size), fill=bg_color)
            initials = (name[0] if name else "?").upper()
            tw = get_text_width(draw, initials, font)
            draw.text(((size - tw) / 2, (size - font.size) / 2 - 2), initials, font=font, fill="white")
            return img
            
        img = ImageOps.fit(img, (size, size), method=Image.Resampling.LANCZOS)
        mask = Image.new("L", (size, size), 0)
        draw = ImageDraw.Draw(mask)
        draw.ellipse((0, 0, size, size), fill=255)
        
        res = Image.new("RGBA", (size, size), (0,0,0,0))
        res.paste(img, (0, 0), mask)
        return res

    # --- Engine Processor ---
    def generate(self, data):
        messages_data = data.get("messages", [])
        nodes = [MessageNode(msg, self) for msg in messages_data]
            
        padding = 40
        spacing = 5 
        
        max_w = sum_h = 0
        for node in nodes:
            max_w = max(max_w, node.total_width)
            sum_h += node.total_height + spacing
        sum_h -= spacing if sum_h > 0 else 0
        
        msg_type = data.get("type", "quote")
        canvas_w = data.get("width")
        canvas_h = data.get("height")
        
        if msg_type == "stories":
            if not canvas_w: canvas_w = 720
            if not canvas_h: canvas_h = 1280
            
        if not canvas_w:
            canvas_w = max_w + padding * 2
        if not canvas_h:
            canvas_h = sum_h + padding * 2
            
        start_x = (canvas_w - max_w) // 2
        start_y = (canvas_h - sum_h) // 2
        
        bg_color = data.get("backgroundColor", "#1a1a1a")
        img = get_background(bg_color, int(canvas_w), int(canvas_h))
        
        current_y = start_y
        for i, node in enumerate(nodes):
            is_last = (i == len(nodes) - 1)
            node.draw(img, start_x, current_y, is_last=is_last)
            current_y += node.total_height + spacing
            
        scale = data.get("scale", 2)
        if scale != 1 and scale > 0:
            img = img.resize((int(canvas_w * scale), int(canvas_h * scale)), Image.Resampling.LANCZOS)
            
        fmt = data.get("format", "png").lower()
        if fmt not in ["png", "webp", "jpeg"]:
            fmt = "png"
            
        output = io.BytesIO()
        img.save(output, format=fmt.upper())
        output.seek(0)
        
        if data.get("ext"):
            return output.read()
            
        return {
            "type": "quote",
            "image": base64.b64encode(output.read()).decode('utf-8')
        }


class MessageNode:
    def __init__(self, msg_data, api_ref):
        self.data = msg_data
        self.api = api_ref
        
        self.avatar_size = 42
        self.padding = 10
        self.bubble_bg = "#182533" 
        self.text_color = "#ffffff"
        self.max_bubble_width = 450
        
        self.f_bold = self.api.get_font('bold', 16)
        self.f_reg = self.api.get_font('regular', 16)
        self.f_reply_bold = self.api.get_font('bold', 14)
        self.f_reply_reg = self.api.get_font('regular', 14)
        
        self.calculate_layout()
        
    def calculate_layout(self):
        draw = ImageDraw.Draw(Image.new("RGB", (1,1)))
        
        frm = self.data.get("from", {})
        self.author_name = frm.get("name") or frm.get("first_name", "Unknown")
        self.name_width = get_text_width(draw, self.author_name, self.f_bold)
        self.name_height = 18
        self.author_color = get_user_color(frm.get("id", 1))
        
        self.reply_width = self.reply_height = 0
        if "replyMessage" in self.data:
            reply = self.data["replyMessage"]
            r_frm = reply.get("from", {})
            self.reply_name = r_frm.get("name") or r_frm.get("first_name", "Unknown")
            self.reply_text = reply.get("text", "").replace("\n", " ")
            self.reply_color = get_user_color(r_frm.get("id", 1))
            
            self.reply_name_width = get_text_width(draw, self.reply_name, self.f_reply_bold)
            
            max_r_width = self.max_bubble_width - self.padding * 2 - 12
            while len(self.reply_text) > 0 and self.api.measure_word(self.reply_text, self.f_reply_reg, draw) > max_r_width:
                self.reply_text = self.reply_text[:-1]
            if len(self.reply_text) < len(reply.get("text", "")):
                self.reply_text += "..."
                
            self.reply_text_width = self.api.measure_word(self.reply_text, self.f_reply_reg, draw)
            self.reply_width = max(self.reply_name_width, self.reply_text_width) + 12
            self.reply_height = 36 
            
        text = self.data.get("text", "")
        self.lines = self.api.get_text_lines_with_emojis(text, self.f_reg, self.max_bubble_width - self.padding*2, draw)
        
        self.text_width = self.text_height = 0
        for line in self.lines:
            w = self.api.measure_word(line, self.f_reg, draw) if line else 0
            self.text_width = max(self.text_width, w)
            self.text_height += 20 
            
        self.time_text = "12:00" 
        self.time_font = self.api.get_font('regular', 12)
        self.time_width = get_text_width(draw, self.time_text, self.time_font)
        
        self.bubble_width = max(
            self.name_width + 40, 
            self.reply_width,
            self.text_width + self.time_width + 15
        ) + self.padding * 2
        
        self.bubble_height = self.padding * 2 + self.name_height
        if self.reply_height > 0:
            self.bubble_height += self.reply_height + 4
        self.bubble_height += self.text_height + 6
        
        self.total_width = self.avatar_size + 15 + self.bubble_width
        self.total_height = max(self.avatar_size, self.bubble_height)
        
    def draw(self, base_img, x, y, is_last=True):
        avatar_y = y + self.total_height - self.avatar_size
        frm = self.data.get("from", {})
        photo_url = frm.get("photo", {}).get("url", "")
        avatar_img = self.api.get_circle_avatar(photo_url, self.avatar_size, self.author_name, self.author_color, self.f_bold)
        
        base_img.paste(avatar_img, (int(x), int(avatar_y)), avatar_img)
        
        bubble_x = int(x + self.avatar_size + 15)
        bubble_y = int(y + self.total_height - self.bubble_height)
        
        draw = ImageDraw.Draw(base_img)
        
        if is_last:
            draw.polygon([
                (bubble_x, bubble_y + self.bubble_height - 12),
                (bubble_x - 8, bubble_y + self.bubble_height),
                (bubble_x + 15, bubble_y + self.bubble_height)
            ], fill=self.bubble_bg)
            
        draw.rounded_rectangle(
            [bubble_x, bubble_y, bubble_x + self.bubble_width, bubble_y + self.bubble_height],
            radius=12, fill=self.bubble_bg
        )
        
        cur_y = bubble_y + self.padding
        draw.text((bubble_x + self.padding, cur_y), self.author_name, font=self.f_bold, fill=self.author_color)
        cur_y += self.name_height + 4
        
        if self.reply_height > 0:
            line_x = bubble_x + self.padding
            draw.line([(line_x, cur_y), (line_x, cur_y + self.reply_height - 4)], fill=self.reply_color, width=3)
            draw.text((line_x + 8, cur_y), self.reply_name, font=self.f_reply_bold, fill=self.reply_color)
            self.api.draw_line_with_emojis(draw, base_img, line_x + 8, cur_y + 18, self.reply_text, self.f_reply_reg, "#aaaaaa")
            cur_y += self.reply_height
            
        for line in self.lines:
            if line:
                self.api.draw_line_with_emojis(draw, base_img, bubble_x + self.padding, cur_y, line, self.f_reg, self.text_color)
            cur_y += 20
            
        draw.text((bubble_x + self.bubble_width - self.time_width - 10, bubble_y + self.bubble_height - 18), self.time_text, font=self.time_font, fill="#888888")


if __name__ == "__main__":
    api = PythonQuoteAPI()
    
    payload = {
        "type": "quote",
        "format": "png",
        "backgroundColor": "#111/#333", 
        "width": 640,
        "height": 512,
        "scale": 2.5,
        "messages": [
            {
                "from": {
                    "id": 12345,
                    "name": "Alex (Admin)",
                    "photo": {
                        "url": "https://avatars.githubusercontent.com/u/9919?v=4"
                    }
                },
                "text": "Hello world! This is a test of the Python PIL Quote Port. 🚀 It accurately formats lines and adds native Emoji support from Twemoji APIs."
            },
            {
                "from": {
                    "id": 67890,
                    "name": "Sam",
                },
                "text": "Awesome! Backgrounds and bubbles look incredible too! 🔥🎉",
                "replyMessage": {
                    "from": {
                        "id": 12345,
                        "name": "Alex (Admin)"
                    },
                    "text": "Hello world! This is a test of the Python PIL Quote Port. 🚀"
                }
            }
        ]
    }
    
    print("Generating quote image...")
    result = api.generate(payload)
    
    img_data = base64.b64decode(result["image"])
    with open("output.png", "wb") as f:
        f.write(img_data)
        
    print("Quote Generated! File saved as `output.png`")
