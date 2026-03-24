from __future__ import annotations

import argparse
import ctypes
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageColor, ImageOps, ImageTk
from tkinterdnd2 import DND_FILES, TkinterDnD


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
RESAMPLING = getattr(Image, "Resampling", Image).LANCZOS
LAYOUT_MODES = ("horizontal", "vertical", "flow", "grid", "free")
MAX_CROP_PERCENT = 95
WALLPAPER_PRESETS: dict[str, tuple[str, int, int]] = {
    "off": ("关闭", 0, 0),
    "desktop_16_9": ("普通屏 16:9", 16, 9),
    "desktop_16_10": ("办公屏 16:10", 16, 10),
    "ultrawide_21_9": ("带鱼屏 21:9", 21, 9),
    "superwide_32_9": ("超级带鱼 32:9", 32, 9),
    "phone_9_16": ("手机竖屏 9:16", 9, 16),
    "phone_19_5_9": ("全面屏 19.5:9", 19.5, 9),
    "phone_20_9": ("全面屏 20:9", 20, 9),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="图片拼接工具，支持图形化编辑和命令行导出。")
    parser.add_argument("images", nargs="*", help="输入图片路径")
    parser.add_argument("-o", "--output", help="输出图片路径")
    parser.add_argument("--height", type=int, default=0, help="横向拼接时统一高度")
    parser.add_argument("--width", type=int, default=0, help="纵向拼接时统一宽度")
    parser.add_argument("--gap", type=int, default=20, help="图片之间的间距，默认 20")
    parser.add_argument("--padding", type=int, default=20, help="画布四周留白，默认 20")
    parser.add_argument("--columns", type=int, default=3, help="flow/grid 模式列数，默认 3")
    parser.add_argument("--wallpaper", choices=list(WALLPAPER_PRESETS.keys()), default="off", help="壁纸比例预设")
    parser.add_argument("--bg", default="#ffffff", help="背景颜色")
    parser.add_argument("--quality", type=int, default=95, help="JPG/WebP 输出质量")
    parser.add_argument("--mode", choices=LAYOUT_MODES, default="horizontal", help="拼接模式")
    parser.add_argument("--gui", action="store_true", help="强制启动图形界面")
    return parser.parse_args()


def normalize_paths(paths: Iterable[str | Path]) -> list[Path]:
    normalized = []
    for raw_path in paths:
        path = Path(raw_path).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"找不到图片: {path}")
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"不支持的图片格式: {path}")
        normalized.append(path)
    return normalized


def parse_drop_paths(root: tk.Misc, raw_data: str) -> list[Path]:
    try:
        parts = root.tk.splitlist(raw_data)
    except tk.TclError:
        parts = [raw_data]
    return normalize_paths(parts)


def load_rgba_image(image_path: Path) -> Image.Image:
    with Image.open(image_path) as image:
        fixed = ImageOps.exif_transpose(image)
        return fixed.convert("RGBA")


def flatten_to_background(image: Image.Image, background_color: tuple[int, int, int]) -> Image.Image:
    background = Image.new("RGB", image.size, background_color)
    alpha = image.getchannel("A") if "A" in image.getbands() else None
    background.paste(image.convert("RGB"), mask=alpha)
    return background


def clamp_crop_pair(start_value: int, end_value: int) -> tuple[int, int]:
    start_value = min(max(int(start_value), 0), MAX_CROP_PERCENT)
    end_value = min(max(int(end_value), 0), MAX_CROP_PERCENT)
    if start_value + end_value >= MAX_CROP_PERCENT:
        if start_value >= end_value:
            start_value = MAX_CROP_PERCENT - 1 - end_value
        else:
            end_value = MAX_CROP_PERCENT - 1 - start_value
    return max(start_value, 0), max(end_value, 0)


def get_wallpaper_ratio(preset_key: str) -> tuple[float, float] | None:
    preset = WALLPAPER_PRESETS.get(preset_key)
    if not preset:
        return None
    _, width_ratio, height_ratio = preset
    if width_ratio <= 0 or height_ratio <= 0:
        return None
    return float(width_ratio), float(height_ratio)


def get_primary_screen_size() -> tuple[int, int] | None:
    try:
        user32 = ctypes.windll.user32
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        if width > 0 and height > 0:
            return width, height
    except Exception:
        return None
    return None


def recommend_wallpaper_preset(screen_width: int, screen_height: int) -> str:
    screen_ratio = screen_width / max(screen_height, 1)
    best_key = "off"
    best_score = None
    for preset_key, (_, width_ratio, height_ratio) in WALLPAPER_PRESETS.items():
        if preset_key == "off":
            continue
        preset_ratio = float(width_ratio) / float(height_ratio)
        score = abs(screen_ratio - preset_ratio)
        if best_score is None or score < best_score:
            best_score = score
            best_key = preset_key
    return best_key


def set_desktop_wallpaper(image_path: Path) -> None:
    absolute_path = str(image_path.expanduser().resolve())
    user32 = ctypes.windll.user32
    SPI_SETDESKWALLPAPER = 20
    SPIF_UPDATEINIFILE = 0x01
    SPIF_SENDCHANGE = 0x02
    result = user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, absolute_path, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    if not result:
        raise OSError("设置桌面壁纸失败")


@dataclass
class ImageItem:
    path: Path
    source_image: Image.Image
    scale_percent: int = 100
    x: int = 0
    y: int = 0
    crop_left: int = 0
    crop_top: int = 0
    crop_right: int = 0
    crop_bottom: int = 0
    flow_span: int = 0
    thumb_tk: ImageTk.PhotoImage | None = field(default=None, repr=False)

    @property
    def label(self) -> str:
        return self.path.name

    def clamp_crop(self) -> None:
        self.crop_left, self.crop_right = clamp_crop_pair(self.crop_left, self.crop_right)
        self.crop_top, self.crop_bottom = clamp_crop_pair(self.crop_top, self.crop_bottom)

    def render_cropped(self) -> Image.Image:
        self.clamp_crop()
        width, height = self.source_image.size
        left = min(width - 1, round(width * self.crop_left / 100))
        top = min(height - 1, round(height * self.crop_top / 100))
        right = max(left + 1, width - round(width * self.crop_right / 100))
        bottom = max(top + 1, height - round(height * self.crop_bottom / 100))
        return self.source_image.crop((left, top, right, bottom))

    @property
    def cropped_size(self) -> tuple[int, int]:
        return self.render_cropped().size

    @property
    def scaled_size(self) -> tuple[int, int]:
        crop_width, crop_height = self.cropped_size
        ratio = max(self.scale_percent, 1) / 100
        width = max(1, round(crop_width * ratio))
        height = max(1, round(crop_height * ratio))
        return width, height

    def render_scaled(self, width: int | None = None, height: int | None = None) -> Image.Image:
        cropped = self.render_cropped()
        if width is None or height is None:
            width, height = self.scaled_size
        return cropped.resize((width, height), RESAMPLING)

    def to_dict(self, base_dir: Path | None = None) -> dict[str, object]:
        path_value = self.path
        if base_dir is not None:
            try:
                path_value = self.path.relative_to(base_dir)
            except ValueError:
                path_value = self.path
        return {
            "path": str(path_value),
            "scale_percent": self.scale_percent,
            "x": self.x,
            "y": self.y,
            "crop_left": self.crop_left,
            "crop_top": self.crop_top,
            "crop_right": self.crop_right,
            "crop_bottom": self.crop_bottom,
            "flow_span": self.flow_span,
        }


class StitchProject:
    def __init__(self) -> None:
        self.items: list[ImageItem] = []
        self.mode = "horizontal"
        self.gap = 20
        self.padding = 20
        self.background = "#ffffff"
        self.target_height = 0
        self.target_width = 0
        self.columns = 3
        self.wallpaper_preset = "off"

    def add_images(self, image_paths: Iterable[Path]) -> None:
        for path in image_paths:
            self.items.append(ImageItem(path=path, source_image=load_rgba_image(path)))
        self.reset_free_layout()

    def remove_item(self, index: int) -> None:
        del self.items[index]
        self.reset_free_layout()

    def move_item(self, old_index: int, new_index: int) -> int:
        if old_index == new_index:
            return old_index
        item = self.items.pop(old_index)
        self.items.insert(new_index, item)
        return new_index

    def reset_free_layout(self) -> None:
        x = self.padding
        y = self.padding
        row_height = 0
        max_width = 1600
        for item in self.items:
            width, height = item.scaled_size
            if x > self.padding and x + width > max_width:
                x = self.padding
                y += row_height + self.gap
                row_height = 0
            item.x = x
            item.y = y
            x += width + self.gap
            row_height = max(row_height, height)

    def _layout_horizontal(self) -> tuple[list[dict[str, int | ImageItem]], tuple[int, int]]:
        target_height = max(
            self.target_height if self.target_height > 0 else 0,
            max(item.scaled_size[1] for item in self.items),
        )
        placements = []
        x = self.padding
        max_height = 0
        for item in self.items:
            _, source_height = item.scaled_size
            ratio = target_height / max(source_height, 1)
            base_width, _ = item.scaled_size
            width = max(1, round(base_width * ratio))
            height = target_height
            placements.append({"item": item, "x": x, "y": self.padding, "width": width, "height": height})
            x += width + self.gap
            max_height = max(max_height, height)
        canvas_width = x - self.gap + self.padding if placements else self.padding * 2
        canvas_height = max_height + self.padding * 2
        return placements, (canvas_width, canvas_height)

    def _layout_vertical(self) -> tuple[list[dict[str, int | ImageItem]], tuple[int, int]]:
        target_width = max(
            self.target_width if self.target_width > 0 else 0,
            max(item.scaled_size[0] for item in self.items),
        )
        placements = []
        y = self.padding
        max_width = 0
        for item in self.items:
            source_width, base_height = item.scaled_size
            ratio = target_width / max(source_width, 1)
            width = target_width
            height = max(1, round(base_height * ratio))
            placements.append({"item": item, "x": self.padding, "y": y, "width": width, "height": height})
            y += height + self.gap
            max_width = max(max_width, width)
        canvas_width = max_width + self.padding * 2
        canvas_height = y - self.gap + self.padding if placements else self.padding * 2
        return placements, (canvas_width, canvas_height)

    def _layout_free(self) -> tuple[list[dict[str, int | ImageItem]], tuple[int, int]]:
        placements = []
        max_right = self.padding * 2
        max_bottom = self.padding * 2
        for item in self.items:
            width, height = item.scaled_size
            placements.append({"item": item, "x": item.x, "y": item.y, "width": width, "height": height})
            max_right = max(max_right, item.x + width + self.padding)
            max_bottom = max(max_bottom, item.y + height + self.padding)
        return placements, (max_right, max_bottom)

    def _layout_flow(self) -> tuple[list[dict[str, int | ImageItem]], tuple[int, int]]:
        columns = max(1, self.columns)
        total_width = self.target_width if self.target_width > 0 else 1200
        inner_width = max(200, total_width - self.padding * 2)
        min_column_width = max(item.scaled_size[0] for item in self.items)
        column_width = max(40, (inner_width - self.gap * (columns - 1)) // columns, min_column_width)
        column_heights = [self.padding for _ in range(columns)]
        placements = []

        for item in self.items:
            source_width, source_height = item.scaled_size
            if item.flow_span > 0:
                span = min(max(item.flow_span, 1), columns)
            else:
                span = 1
                if columns >= 2 and source_width > source_height:
                    span = 2

            if span > 1:
                span_width = column_width * span + self.gap * (span - 1)
                ratio = span_width / max(source_width, 1)
                width = span_width
                candidate_columns = list(range(columns - span + 1))
                column_index = min(
                    candidate_columns,
                    key=lambda idx: max(column_heights[idx : idx + span]),
                )
                y = max(column_heights[column_index : column_index + span])
            else:
                ratio = column_width / max(source_width, 1)
                width = column_width
                column_index = min(range(columns), key=lambda idx: column_heights[idx])
                y = column_heights[column_index]

            height = max(1, round(source_height * ratio))
            x = self.padding + column_index * (column_width + self.gap)
            placements.append({"item": item, "x": x, "y": y, "width": width, "height": height})
            if span > 1:
                for idx in range(column_index, column_index + span):
                    column_heights[idx] = y + height + self.gap
            else:
                column_heights[column_index] = y + height + self.gap

        canvas_width = column_width * columns + self.gap * (columns - 1) + self.padding * 2
        canvas_height = max(column_heights) - self.gap + self.padding if placements else self.padding * 2
        return placements, (canvas_width, canvas_height)

    def _layout_grid(self) -> tuple[list[dict[str, int | ImageItem]], tuple[int, int]]:
        columns = max(1, self.columns)
        total_width = self.target_width if self.target_width > 0 else 1200
        inner_width = max(200, total_width - self.padding * 2)
        min_cell_width = max(item.scaled_size[0] for item in self.items)
        cell_width = max(40, (inner_width - self.gap * (columns - 1)) // columns, min_cell_width)
        placements = []
        rows: list[list[dict[str, int | ImageItem]]] = []
        current_row: list[dict[str, int | ImageItem]] = []

        for item in self.items:
            source_width, source_height = item.scaled_size
            ratio = cell_width / max(source_width, 1)
            width = cell_width
            height = max(1, round(source_height * ratio))
            current_row.append({"item": item, "width": width, "height": height})
            if len(current_row) == columns:
                rows.append(current_row)
                current_row = []
        if current_row:
            rows.append(current_row)

        y = self.padding
        for row in rows:
            row_height = max(int(entry["height"]) for entry in row)
            for column_index, entry in enumerate(row):
                x = self.padding + column_index * (cell_width + self.gap)
                width = int(entry["width"])
                height = int(entry["height"])
                y_offset = (row_height - height) // 2
                placements.append(
                    {
                        "item": entry["item"],
                        "x": x,
                        "y": y + y_offset,
                        "width": width,
                        "height": height,
                    }
                )
            y += row_height + self.gap

        canvas_width = cell_width * columns + self.gap * (columns - 1) + self.padding * 2
        canvas_height = y - self.gap + self.padding if placements else self.padding * 2
        return placements, (canvas_width, canvas_height)

    def get_layout(self) -> tuple[list[dict[str, int | ImageItem]], tuple[int, int]]:
        if not self.items:
            return [], (800, 600)
        if self.mode == "horizontal":
            placements, size = self._layout_horizontal()
        elif self.mode == "vertical":
            placements, size = self._layout_vertical()
        elif self.mode == "flow":
            placements, size = self._layout_flow()
        elif self.mode == "grid":
            placements, size = self._layout_grid()
        else:
            placements, size = self._layout_free()
        return self.apply_wallpaper_frame(placements, size)

    def apply_wallpaper_frame(
        self,
        placements: list[dict[str, int | ImageItem]],
        size: tuple[int, int],
    ) -> tuple[list[dict[str, int | ImageItem]], tuple[int, int]]:
        ratio = get_wallpaper_ratio(self.wallpaper_preset)
        if ratio is None:
            return placements, size

        width_ratio, height_ratio = ratio
        canvas_width, canvas_height = size
        target_ratio = width_ratio / height_ratio
        content_ratio = canvas_width / max(canvas_height, 1)
        framed_width = canvas_width
        framed_height = canvas_height

        if content_ratio > target_ratio:
            framed_height = max(canvas_height, round(canvas_width / target_ratio))
        else:
            framed_width = max(canvas_width, round(canvas_height * target_ratio))

        offset_x = (framed_width - canvas_width) // 2
        offset_y = (framed_height - canvas_height) // 2
        if offset_x == 0 and offset_y == 0:
            return placements, size

        framed = []
        for placement in placements:
            framed.append(
                {
                    **placement,
                    "x": int(placement["x"]) + offset_x,
                    "y": int(placement["y"]) + offset_y,
                }
            )
        return framed, (framed_width, framed_height)

    def export(self, output_path: Path, quality: int = 95) -> Path:
        placements, (canvas_width, canvas_height) = self.get_layout()
        background_rgb = ImageColor.getrgb(self.background)
        canvas = Image.new("RGB", (max(1, canvas_width), max(1, canvas_height)), background_rgb)

        for placement in placements:
            item = placement["item"]
            assert isinstance(item, ImageItem)
            width = int(placement["width"])
            height = int(placement["height"])
            rendered = item.render_scaled(width=width, height=height)
            flattened = flatten_to_background(rendered, background_rgb)
            canvas.paste(flattened, (int(placement["x"]), int(placement["y"])))

        output_path.parent.mkdir(parents=True, exist_ok=True)
        save_kwargs = {}
        if output_path.suffix.lower() in {".jpg", ".jpeg", ".webp"}:
            save_kwargs["quality"] = max(1, min(quality, 100))
        canvas.save(output_path, **save_kwargs)
        return output_path

    def to_dict(self, base_dir: Path | None = None) -> dict[str, object]:
        return {
            "version": 1,
            "mode": self.mode,
            "gap": self.gap,
            "padding": self.padding,
            "background": self.background,
            "target_height": self.target_height,
            "target_width": self.target_width,
            "columns": self.columns,
            "wallpaper_preset": self.wallpaper_preset,
            "items": [item.to_dict(base_dir=base_dir) for item in self.items],
        }

    @classmethod
    def from_dict(cls, data: dict[str, object], base_dir: Path) -> "StitchProject":
        project = cls()
        project.mode = str(data.get("mode", "horizontal"))
        project.gap = max(int(data.get("gap", 20)), 0)
        project.padding = max(int(data.get("padding", 20)), 0)
        project.background = str(data.get("background", "#ffffff"))
        project.target_height = max(int(data.get("target_height", 0)), 0)
        project.target_width = max(int(data.get("target_width", 0)), 0)
        project.columns = max(int(data.get("columns", 3)), 1)
        project.wallpaper_preset = str(data.get("wallpaper_preset", "off"))

        raw_items = data.get("items", [])
        if not isinstance(raw_items, list):
            raise ValueError("项目文件 items 格式无效")

        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                raise ValueError("项目文件中的图片条目格式无效")
            raw_path = Path(str(raw_item.get("path", "")))
            if not raw_path.is_absolute():
                raw_path = (base_dir / raw_path).resolve()
            image = load_rgba_image(raw_path)
            item = ImageItem(path=raw_path, source_image=image)
            item.scale_percent = max(int(raw_item.get("scale_percent", 100)), 1)
            item.x = int(raw_item.get("x", 0))
            item.y = int(raw_item.get("y", 0))
            item.crop_left = int(raw_item.get("crop_left", 0))
            item.crop_top = int(raw_item.get("crop_top", 0))
            item.crop_right = int(raw_item.get("crop_right", 0))
            item.crop_bottom = int(raw_item.get("crop_bottom", 0))
            item.flow_span = max(int(raw_item.get("flow_span", 0)), 0)
            item.clamp_crop()
            project.items.append(item)

        return project


def save_project_file(project: StitchProject, project_path: Path) -> Path:
    project_path.parent.mkdir(parents=True, exist_ok=True)
    payload = project.to_dict(base_dir=project_path.parent)
    project_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return project_path


def load_project_file(project_path: Path) -> StitchProject:
    data = json.loads(project_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("项目文件格式无效")
    return StitchProject.from_dict(data, base_dir=project_path.parent)


def run_cli(args: argparse.Namespace) -> int:
    image_paths = normalize_paths(args.images)
    if len(image_paths) < 2:
        raise ValueError("命令行模式至少需要 2 张图片")

    project = StitchProject()
    project.mode = args.mode
    project.gap = max(args.gap, 0)
    project.padding = max(args.padding, 0)
    project.background = args.bg
    project.target_height = max(args.height, 0)
    project.target_width = max(args.width, 0)
    project.columns = max(args.columns, 1)
    project.wallpaper_preset = args.wallpaper
    project.add_images(image_paths)

    output_path = Path(args.output or "stitched_output.jpg").expanduser().resolve()
    result = project.export(output_path, quality=args.quality)
    print(f"已生成: {result}")
    return 0


class StitcherApp:
    def __init__(self, root: tk.Tk, project: StitchProject) -> None:
        self.root = root
        self.project = project
        self.root.title("图片拼接工具")
        self.root.geometry("1540x960")
        self.root.minsize(1220, 780)

        self.mode_var = tk.StringVar(value=self.project.mode)
        self.gap_var = tk.IntVar(value=self.project.gap)
        self.padding_var = tk.IntVar(value=self.project.padding)
        self.bg_var = tk.StringVar(value=self.project.background)
        self.target_height_var = tk.IntVar(value=self.project.target_height)
        self.target_width_var = tk.IntVar(value=self.project.target_width)
        self.columns_var = tk.IntVar(value=self.project.columns)
        self.wallpaper_var = tk.StringVar(value=self.project.wallpaper_preset)
        self.scale_var = tk.IntVar(value=100)
        self.flow_span_var = tk.IntVar(value=0)
        self.flow_span_preset_var = tk.StringVar(value="auto")
        self.crop_left_var = tk.IntVar(value=0)
        self.crop_top_var = tk.IntVar(value=0)
        self.crop_right_var = tk.IntVar(value=0)
        self.crop_bottom_var = tk.IntVar(value=0)
        self.selected_index: int | None = None
        self.dragging = False
        self.drag_item_index: int | None = None
        self.drag_start_x = 0
        self.drag_start_y = 0
        self.drag_origin_x = 0
        self.drag_origin_y = 0
        self.drag_preview_start_x = 0
        self.drag_preview_start_y = 0
        self.canvas_scale = 1.0
        self.canvas_offset_x = 0
        self.canvas_offset_y = 0
        self.render_cache: list[dict[str, int | float]] = []
        self.project_file_path: Path | None = None
        self.last_output_path: Path | None = None
        self.screen_size = get_primary_screen_size()
        self.recommended_wallpaper = (
            recommend_wallpaper_preset(*self.screen_size) if self.screen_size is not None else "off"
        )
        self.ui_ready = False

        self._build_ui()
        self._bind_events()
        self.ui_ready = True
        self.refresh_all()

    def _build_ui(self) -> None:
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)

        sidebar = ttk.Frame(self.root, padding=12)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.rowconfigure(2, weight=1)

        controls = ttk.LabelFrame(sidebar, text="全局设置", padding=10)
        controls.grid(row=0, column=0, sticky="ew")
        controls.columnconfigure(1, weight=1)

        ttk.Label(controls, text="排列模式").grid(row=0, column=0, sticky="nw")
        mode_frame = ttk.Frame(controls)
        mode_frame.grid(row=0, column=1, sticky="ew", pady=2)
        mode_frame.columnconfigure((0, 1), weight=1)
        ttk.Radiobutton(mode_frame, text="横向", value="horizontal", variable=self.mode_var).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(mode_frame, text="纵向", value="vertical", variable=self.mode_var).grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(mode_frame, text="瀑布流", value="flow", variable=self.mode_var).grid(row=1, column=0, sticky="w")
        ttk.Radiobutton(mode_frame, text="九宫格", value="grid", variable=self.mode_var).grid(row=1, column=1, sticky="w")
        ttk.Radiobutton(mode_frame, text="自由摆放", value="free", variable=self.mode_var).grid(row=2, column=0, columnspan=2, sticky="w")

        ttk.Label(controls, text="间距").grid(row=1, column=0, sticky="w")
        ttk.Spinbox(controls, from_=0, to=500, textvariable=self.gap_var, width=10, command=self.on_global_change).grid(row=1, column=1, sticky="ew", pady=2)

        ttk.Label(controls, text="留白").grid(row=2, column=0, sticky="w")
        ttk.Spinbox(controls, from_=0, to=500, textvariable=self.padding_var, width=10, command=self.on_global_change).grid(row=2, column=1, sticky="ew", pady=2)

        ttk.Label(controls, text="背景").grid(row=3, column=0, sticky="w")
        bg_frame = ttk.Frame(controls)
        bg_frame.grid(row=3, column=1, sticky="ew", pady=2)
        bg_frame.columnconfigure(0, weight=1)
        ttk.Entry(bg_frame, textvariable=self.bg_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(bg_frame, text="选色", command=self.choose_background).grid(row=0, column=1, padx=(6, 0))

        ttk.Label(controls, text="横向高度").grid(row=4, column=0, sticky="w")
        ttk.Spinbox(controls, from_=0, to=8000, textvariable=self.target_height_var, width=10, command=self.on_global_change).grid(row=4, column=1, sticky="ew", pady=2)

        ttk.Label(controls, text="纵向宽度").grid(row=5, column=0, sticky="w")
        ttk.Spinbox(controls, from_=0, to=8000, textvariable=self.target_width_var, width=10, command=self.on_global_change).grid(row=5, column=1, sticky="ew", pady=2)

        ttk.Label(controls, text="列数").grid(row=6, column=0, sticky="w")
        ttk.Spinbox(controls, from_=1, to=9, textvariable=self.columns_var, width=10, command=self.on_global_change).grid(row=6, column=1, sticky="ew", pady=2)

        ttk.Label(controls, text="壁纸模式").grid(row=7, column=0, sticky="w")
        wallpaper_values = [f"{label} ({key})" for key, (label, _, _) in WALLPAPER_PRESETS.items()]
        self.wallpaper_combo = ttk.Combobox(controls, state="readonly", values=wallpaper_values)
        self.wallpaper_combo.grid(row=7, column=1, sticky="ew", pady=2)
        self.wallpaper_combo.bind("<<ComboboxSelected>>", self.on_wallpaper_select)
        self.wallpaper_combo.set(self._wallpaper_display_value(self.wallpaper_var.get()))

        device_frame = ttk.Frame(controls)
        device_frame.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.screen_info_var = tk.StringVar(value="当前屏幕: 未检测到")
        self.wallpaper_suggestion_var = tk.StringVar(value="推荐壁纸模式: 关闭")
        if self.screen_size is not None:
            sw, sh = self.screen_size
            self.screen_info_var.set(f"当前屏幕: {sw}x{sh} ({sw/sh:.3f})")
            self.wallpaper_suggestion_var.set(
                f"推荐壁纸模式: {WALLPAPER_PRESETS[self.recommended_wallpaper][0]}"
            )
        ttk.Label(device_frame, textvariable=self.screen_info_var, foreground="#4b5563").grid(row=0, column=0, sticky="w")
        ttk.Label(device_frame, textvariable=self.wallpaper_suggestion_var, foreground="#4b5563").grid(row=1, column=0, sticky="w")
        ttk.Button(device_frame, text="使用推荐", command=self.use_recommended_wallpaper).grid(row=0, column=1, rowspan=2, padx=(8, 0), sticky="e")

        hint_frame = ttk.Frame(controls)
        hint_frame.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Label(hint_frame, text="可把图片拖到桌面快捷方式或 bat 启动器上直接打开。", foreground="#4b5563").grid(row=0, column=0, sticky="w")

        actions = ttk.Frame(sidebar, padding=(0, 10, 0, 10))
        actions.grid(row=1, column=0, sticky="ew")
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)
        ttk.Button(actions, text="添加图片", command=self.add_images).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Button(actions, text="导出图片", command=self.export_image).grid(row=0, column=1, sticky="ew")
        ttk.Button(actions, text="保存项目", command=self.save_project).grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(6, 0))
        ttk.Button(actions, text="加载项目", command=self.load_project).grid(row=1, column=1, sticky="ew", pady=(6, 0))
        ttk.Button(actions, text="自动排布", command=self.auto_arrange_free).grid(row=2, column=0, sticky="ew", padx=(0, 6), pady=(6, 0))
        ttk.Button(actions, text="重置裁剪", command=self.reset_crop_for_selected).grid(row=2, column=1, sticky="ew", pady=(6, 0))
        ttk.Button(actions, text="设为桌面壁纸", command=self.export_and_set_wallpaper).grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))

        list_frame = ttk.LabelFrame(sidebar, text="图片列表", padding=8)
        list_frame.grid(row=2, column=0, sticky="nsew")
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)

        self.image_list = tk.Listbox(list_frame, exportselection=False, height=14)
        self.image_list.grid(row=0, column=0, sticky="nsew")
        list_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.image_list.yview)
        list_scroll.grid(row=0, column=1, sticky="ns")
        self.image_list.config(yscrollcommand=list_scroll.set)

        list_actions = ttk.Frame(list_frame)
        list_actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        list_actions.columnconfigure((0, 1, 2), weight=1)
        ttk.Button(list_actions, text="上移", command=lambda: self.shift_selection(-1)).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Button(list_actions, text="下移", command=lambda: self.shift_selection(1)).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(list_actions, text="删除", command=self.remove_selected).grid(row=0, column=2, sticky="ew", padx=(4, 0))

        detail = ttk.LabelFrame(sidebar, text="单图设置", padding=10)
        detail.grid(row=3, column=0, sticky="ew")
        detail.columnconfigure(1, weight=1)

        self.selected_label_var = tk.StringVar(value="未选中")
        ttk.Label(detail, textvariable=self.selected_label_var).grid(row=0, column=0, columnspan=2, sticky="w")

        ttk.Label(detail, text="缩放").grid(row=1, column=0, sticky="w")
        scale_frame = ttk.Frame(detail)
        scale_frame.grid(row=1, column=1, sticky="ew")
        scale_frame.columnconfigure(0, weight=1)
        self.scale_slider = ttk.Scale(scale_frame, from_=10, to=300, orient="horizontal", command=self.on_scale_slide)
        self.scale_slider.grid(row=0, column=0, sticky="ew")
        ttk.Spinbox(scale_frame, from_=10, to=300, textvariable=self.scale_var, width=6, command=self.apply_scale_to_selected).grid(row=0, column=1, padx=(6, 0))

        ttk.Label(detail, text="瀑布流跨列").grid(row=2, column=0, sticky="w")
        span_frame = ttk.Frame(detail)
        span_frame.grid(row=2, column=1, sticky="ew")
        span_frame.columnconfigure(0, weight=1)
        ttk.Spinbox(span_frame, from_=0, to=9, textvariable=self.flow_span_var, width=6, command=self.apply_flow_span_to_selected).grid(row=0, column=0, sticky="w")
        ttk.Label(span_frame, text="0=自动").grid(row=0, column=1, sticky="w", padx=(6, 0))
        preset_frame = ttk.Frame(detail)
        preset_frame.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        preset_frame.columnconfigure((0, 1, 2, 3), weight=1)
        ttk.Radiobutton(preset_frame, text="自动", value="auto", variable=self.flow_span_preset_var, command=self.apply_flow_span_preset_to_selected).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(preset_frame, text="正常", value="normal", variable=self.flow_span_preset_var, command=self.apply_flow_span_preset_to_selected).grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(preset_frame, text="大卡", value="large", variable=self.flow_span_preset_var, command=self.apply_flow_span_preset_to_selected).grid(row=0, column=2, sticky="w")
        ttk.Radiobutton(preset_frame, text="超大卡", value="xlarge", variable=self.flow_span_preset_var, command=self.apply_flow_span_preset_to_selected).grid(row=0, column=3, sticky="w")

        crop_frame = ttk.LabelFrame(detail, text="裁剪百分比", padding=8)
        crop_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        crop_frame.columnconfigure((1, 3), weight=1)

        ttk.Label(crop_frame, text="左").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(crop_frame, from_=0, to=MAX_CROP_PERCENT, textvariable=self.crop_left_var, width=5, command=self.apply_crop_to_selected).grid(row=0, column=1, sticky="ew", padx=(4, 10))
        ttk.Label(crop_frame, text="右").grid(row=0, column=2, sticky="w")
        ttk.Spinbox(crop_frame, from_=0, to=MAX_CROP_PERCENT, textvariable=self.crop_right_var, width=5, command=self.apply_crop_to_selected).grid(row=0, column=3, sticky="ew", padx=(4, 0))

        ttk.Label(crop_frame, text="上").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Spinbox(crop_frame, from_=0, to=MAX_CROP_PERCENT, textvariable=self.crop_top_var, width=5, command=self.apply_crop_to_selected).grid(row=1, column=1, sticky="ew", padx=(4, 10), pady=(6, 0))
        ttk.Label(crop_frame, text="下").grid(row=1, column=2, sticky="w", pady=(6, 0))
        ttk.Spinbox(crop_frame, from_=0, to=MAX_CROP_PERCENT, textvariable=self.crop_bottom_var, width=5, command=self.apply_crop_to_selected).grid(row=1, column=3, sticky="ew", padx=(4, 0), pady=(6, 0))

        self.position_var = tk.StringVar(value="位置: -")
        ttk.Label(detail, textvariable=self.position_var).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self.size_var = tk.StringVar(value="尺寸: -")
        ttk.Label(detail, textvariable=self.size_var).grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))

        hint = ttk.Label(
            detail,
            text="横向/纵向/流式/网格模式拖拽可重排，自由模式拖拽可改位置。\nflow 是瀑布流按最短列补位，grid 配合 3 列就是常见九宫格布局。",
            justify="left",
        )
        hint.grid(row=7, column=0, columnspan=2, sticky="w", pady=(8, 0))

        canvas_wrap = ttk.Frame(self.root, padding=(0, 12, 12, 12))
        canvas_wrap.grid(row=0, column=1, sticky="nsew")
        canvas_wrap.columnconfigure(0, weight=1)
        canvas_wrap.rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(canvas_wrap, bg="#1f2329", highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        x_scroll = ttk.Scrollbar(canvas_wrap, orient="horizontal", command=self.canvas.xview)
        x_scroll.grid(row=1, column=0, sticky="ew")
        y_scroll = ttk.Scrollbar(canvas_wrap, orient="vertical", command=self.canvas.yview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(xscrollcommand=x_scroll.set, yscrollcommand=y_scroll.set)

    def _bind_events(self) -> None:
        self.mode_var.trace_add("write", lambda *_: self.on_global_change())
        self.gap_var.trace_add("write", lambda *_: self.on_global_change())
        self.padding_var.trace_add("write", lambda *_: self.on_global_change())
        self.bg_var.trace_add("write", lambda *_: self.on_global_change())
        self.target_height_var.trace_add("write", lambda *_: self.on_global_change())
        self.target_width_var.trace_add("write", lambda *_: self.on_global_change())
        self.columns_var.trace_add("write", lambda *_: self.on_global_change())
        self.wallpaper_var.trace_add("write", lambda *_: self.on_global_change())
        self.scale_var.trace_add("write", lambda *_: self.apply_scale_to_selected())
        self.flow_span_var.trace_add("write", lambda *_: self.apply_flow_span_to_selected())
        self.crop_left_var.trace_add("write", lambda *_: self.apply_crop_to_selected())
        self.crop_top_var.trace_add("write", lambda *_: self.apply_crop_to_selected())
        self.crop_right_var.trace_add("write", lambda *_: self.apply_crop_to_selected())
        self.crop_bottom_var.trace_add("write", lambda *_: self.apply_crop_to_selected())

        self.image_list.bind("<<ListboxSelect>>", lambda event: self.on_list_select())
        self.canvas.bind("<Configure>", lambda event: self.refresh_canvas())
        self.canvas.bind("<ButtonPress-1>", self.on_canvas_press)
        self.canvas.bind("<B1-Motion>", self.on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_canvas_release)
        self.root.drop_target_register(DND_FILES)
        self.root.dnd_bind("<<Drop>>", self.on_drop_files)
        self.canvas.drop_target_register(DND_FILES)
        self.canvas.dnd_bind("<<Drop>>", self.on_drop_files)

    def _wallpaper_display_value(self, preset_key: str) -> str:
        label, _, _ = WALLPAPER_PRESETS.get(preset_key, WALLPAPER_PRESETS["off"])
        return f"{label} ({preset_key})"

    def on_wallpaper_select(self, event: tk.Event | None = None) -> None:
        raw_value = self.wallpaper_combo.get()
        if raw_value.endswith(")") and "(" in raw_value:
            preset_key = raw_value.rsplit("(", 1)[1][:-1]
            if preset_key in WALLPAPER_PRESETS:
                self.wallpaper_var.set(preset_key)

    def use_recommended_wallpaper(self) -> None:
        if self.recommended_wallpaper not in WALLPAPER_PRESETS:
            return
        self.wallpaper_var.set(self.recommended_wallpaper)
        self.wallpaper_combo.set(self._wallpaper_display_value(self.recommended_wallpaper))

    def add_images(self) -> None:
        file_paths = filedialog.askopenfilenames(
            title="选择图片",
            filetypes=[("图片文件", "*.jpg *.jpeg *.png *.webp *.bmp *.gif *.tif *.tiff"), ("所有文件", "*.*")],
        )
        if not file_paths:
            return
        self.add_images_from_paths(file_paths)

    def add_images_from_paths(self, file_paths: Iterable[str | Path]) -> None:
        try:
            paths = normalize_paths(file_paths)
            self.project.add_images(paths)
            self.refresh_all(select_index=len(self.project.items) - 1)
        except Exception as exc:
            messagebox.showerror("添加图片失败", str(exc))

    def on_drop_files(self, event: tk.Event) -> str:
        try:
            paths = parse_drop_paths(self.root, event.data)
            self.project.add_images(paths)
            self.refresh_all(select_index=len(self.project.items) - 1)
        except Exception as exc:
            messagebox.showerror("拖拽导入失败", str(exc))
        return "break"

    def export_image(self) -> None:
        if not self.project.items:
            messagebox.showwarning("没有图片", "请先添加图片。")
            return
        output_path = filedialog.asksaveasfilename(
            title="导出拼接图片",
            defaultextension=".jpg",
            initialfile="stitched_output.jpg",
            filetypes=[("JPEG 图片", "*.jpg"), ("PNG 图片", "*.png"), ("WebP 图片", "*.webp")],
        )
        if not output_path:
            return
        try:
            self.sync_project_state()
            result = self.project.export(Path(output_path).expanduser().resolve())
            self.last_output_path = result
            messagebox.showinfo("导出完成", f"已生成:\n{result}")
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc))

    def export_and_set_wallpaper(self) -> None:
        if not self.project.items:
            messagebox.showwarning("没有图片", "请先添加图片。")
            return
        output_path = filedialog.asksaveasfilename(
            title="导出并设为桌面壁纸",
            defaultextension=".jpg",
            initialfile="wallpaper_output.jpg",
            filetypes=[("JPEG 图片", "*.jpg"), ("PNG 图片", "*.png"), ("WebP 图片", "*.webp")],
        )
        if not output_path:
            return
        try:
            self.sync_project_state()
            result = self.project.export(Path(output_path).expanduser().resolve())
            self.last_output_path = result
            set_desktop_wallpaper(result)
            messagebox.showinfo("设置成功", f"已导出并设为桌面壁纸:\n{result}")
        except Exception as exc:
            messagebox.showerror("设置壁纸失败", str(exc))

    def save_project(self) -> None:
        self.sync_project_state()
        if not self.project.items:
            messagebox.showwarning("没有图片", "请先添加图片再保存项目。")
            return
        initial_name = "image-stitcher-project.stitch.json"
        if self.project_file_path is not None:
            initial_name = self.project_file_path.name
        output_path = filedialog.asksaveasfilename(
            title="保存项目",
            defaultextension=".stitch.json",
            initialfile=initial_name,
            filetypes=[("拼接项目", "*.stitch.json"), ("JSON 文件", "*.json")],
        )
        if not output_path:
            return
        try:
            self.project_file_path = save_project_file(self.project, Path(output_path).expanduser().resolve())
            self.root.title(f"图片拼接工具 - {self.project_file_path.name}")
            messagebox.showinfo("保存成功", f"项目已保存:\n{self.project_file_path}")
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc))

    def load_project(self) -> None:
        project_path = filedialog.askopenfilename(
            title="加载项目",
            filetypes=[("拼接项目", "*.stitch.json"), ("JSON 文件", "*.json"), ("所有文件", "*.*")],
        )
        if not project_path:
            return
        try:
            loaded_project = load_project_file(Path(project_path).expanduser().resolve())
            self.project = loaded_project
            self.project_file_path = Path(project_path).expanduser().resolve()
            self.mode_var.set(self.project.mode)
            self.gap_var.set(self.project.gap)
            self.padding_var.set(self.project.padding)
            self.bg_var.set(self.project.background)
            self.target_height_var.set(self.project.target_height)
            self.target_width_var.set(self.project.target_width)
            self.columns_var.set(self.project.columns)
            self.wallpaper_var.set(self.project.wallpaper_preset)
            self.wallpaper_combo.set(self._wallpaper_display_value(self.project.wallpaper_preset))
            self.root.title(f"图片拼接工具 - {self.project_file_path.name}")
            self.refresh_all(select_index=0 if self.project.items else None)
        except Exception as exc:
            messagebox.showerror("加载失败", str(exc))

    def choose_background(self) -> None:
        color = colorchooser.askcolor(color=self.bg_var.get(), title="选择背景色")[1]
        if color:
            self.bg_var.set(color)

    def auto_arrange_free(self) -> None:
        self.sync_project_state()
        if self.project.mode == "free":
            self.project.reset_free_layout()
        self.refresh_canvas()
        self.update_selected_info()

    def reset_crop_for_selected(self) -> None:
        if self.selected_index is None or self.selected_index >= len(self.project.items):
            return
        item = self.project.items[self.selected_index]
        item.crop_left = 0
        item.crop_top = 0
        item.crop_right = 0
        item.crop_bottom = 0
        self.update_selected_info()
        self.refresh_canvas()

    def on_global_change(self) -> None:
        if not self.ui_ready:
            return
        self.sync_project_state()
        self.refresh_canvas()

    def on_list_select(self) -> None:
        selection = self.image_list.curselection()
        self.selected_index = selection[0] if selection else None
        self.update_selected_info()
        self.refresh_canvas()

    def shift_selection(self, delta: int) -> None:
        if self.selected_index is None:
            return
        new_index = min(max(self.selected_index + delta, 0), len(self.project.items) - 1)
        self.selected_index = self.project.move_item(self.selected_index, new_index)
        self.refresh_all(select_index=self.selected_index)

    def remove_selected(self) -> None:
        if self.selected_index is None:
            return
        self.project.remove_item(self.selected_index)
        new_index = None
        if self.project.items:
            new_index = min(self.selected_index, len(self.project.items) - 1)
        self.refresh_all(select_index=new_index)

    def on_scale_slide(self, value: str) -> None:
        try:
            scale_value = int(round(float(value)))
        except ValueError:
            return
        if self.scale_var.get() != scale_value:
            self.scale_var.set(scale_value)

    def apply_scale_to_selected(self) -> None:
        if not self.ui_ready or self.selected_index is None or self.selected_index >= len(self.project.items):
            return
        try:
            scale_value = int(self.scale_var.get())
        except tk.TclError:
            return
        scale_value = min(max(scale_value, 10), 300)
        item = self.project.items[self.selected_index]
        changed = item.scale_percent != scale_value
        item.scale_percent = scale_value
        if changed and self.project.mode == "free":
            item.x = max(item.x, self.project.padding)
            item.y = max(item.y, self.project.padding)
        self.refresh_list(select_index=self.selected_index)
        self.update_selected_info()
        self.refresh_canvas()

    def apply_flow_span_to_selected(self) -> None:
        if not self.ui_ready or self.selected_index is None or self.selected_index >= len(self.project.items):
            return
        try:
            span_value = int(self.flow_span_var.get())
        except tk.TclError:
            return
        item = self.project.items[self.selected_index]
        item.flow_span = max(span_value, 0)
        self.refresh_list(select_index=self.selected_index)
        self.update_selected_info()
        self.refresh_canvas()

    def apply_flow_span_preset_to_selected(self) -> None:
        if not self.ui_ready or self.selected_index is None or self.selected_index >= len(self.project.items):
            return
        preset = self.flow_span_preset_var.get()
        columns = max(self.columns_var.get(), 1)
        if preset == "auto":
            span = 0
        elif preset == "normal":
            span = 1
        elif preset == "large":
            span = min(2, columns)
        else:
            span = min(3, columns)
        if self.flow_span_var.get() != span:
            self.flow_span_var.set(span)
        else:
            self.apply_flow_span_to_selected()

    def apply_crop_to_selected(self) -> None:
        if not self.ui_ready or self.selected_index is None or self.selected_index >= len(self.project.items):
            return
        item = self.project.items[self.selected_index]
        try:
            crop_left = self.crop_left_var.get()
            crop_top = self.crop_top_var.get()
            crop_right = self.crop_right_var.get()
            crop_bottom = self.crop_bottom_var.get()
        except tk.TclError:
            return

        item.crop_left = crop_left
        item.crop_top = crop_top
        item.crop_right = crop_right
        item.crop_bottom = crop_bottom
        item.clamp_crop()

        if self.crop_left_var.get() != item.crop_left:
            self.crop_left_var.set(item.crop_left)
        if self.crop_top_var.get() != item.crop_top:
            self.crop_top_var.set(item.crop_top)
        if self.crop_right_var.get() != item.crop_right:
            self.crop_right_var.set(item.crop_right)
        if self.crop_bottom_var.get() != item.crop_bottom:
            self.crop_bottom_var.set(item.crop_bottom)

        self.refresh_list(select_index=self.selected_index)
        self.update_selected_info()
        self.refresh_canvas()

    def sync_project_state(self) -> None:
        self.project.mode = self.mode_var.get()
        self.project.gap = max(self.gap_var.get(), 0)
        self.project.padding = max(self.padding_var.get(), 0)
        self.project.background = self.bg_var.get() or "#ffffff"
        self.project.target_height = max(self.target_height_var.get(), 0)
        self.project.target_width = max(self.target_width_var.get(), 0)
        self.project.columns = max(self.columns_var.get(), 1)
        self.project.wallpaper_preset = self.wallpaper_var.get()

    def refresh_all(self, select_index: int | None = None) -> None:
        self.sync_project_state()
        self.refresh_list(select_index=select_index)
        self.update_selected_info()
        self.refresh_canvas()

    def refresh_list(self, select_index: int | None = None) -> None:
        self.image_list.delete(0, tk.END)
        for index, item in enumerate(self.project.items):
            width, height = item.scaled_size
            crop_flag = ""
            if any((item.crop_left, item.crop_top, item.crop_right, item.crop_bottom)):
                crop_flag = f"  裁[{item.crop_left},{item.crop_top},{item.crop_right},{item.crop_bottom}]"
            span_flag = ""
            if item.flow_span > 0:
                span_flag = f"  跨{item.flow_span}列"
            self.image_list.insert(tk.END, f"{index + 1}. {item.label}  [{width}x{height}]  {item.scale_percent}%{crop_flag}{span_flag}")

        if select_index is None and self.selected_index is not None and self.selected_index < len(self.project.items):
            select_index = self.selected_index
        self.selected_index = select_index

        if select_index is not None and 0 <= select_index < len(self.project.items):
            self.image_list.selection_clear(0, tk.END)
            self.image_list.selection_set(select_index)
            self.image_list.activate(select_index)
            self.image_list.see(select_index)
        else:
            self.image_list.selection_clear(0, tk.END)
            self.selected_index = None

    def update_selected_info(self) -> None:
        if self.selected_index is None or self.selected_index >= len(self.project.items):
            self.selected_label_var.set("未选中")
            self.position_var.set("位置: -")
            self.size_var.set("尺寸: -")
            return

        item = self.project.items[self.selected_index]
        crop_width, crop_height = item.cropped_size
        width, height = item.scaled_size
        self.selected_label_var.set(item.label)
        self.scale_slider.set(item.scale_percent)
        if self.scale_var.get() != item.scale_percent:
            self.scale_var.set(item.scale_percent)
        if self.flow_span_var.get() != item.flow_span:
            self.flow_span_var.set(item.flow_span)
        preset = "auto"
        if item.flow_span == 1:
            preset = "normal"
        elif item.flow_span == 2:
            preset = "large"
        elif item.flow_span >= 3:
            preset = "xlarge"
        if self.flow_span_preset_var.get() != preset:
            self.flow_span_preset_var.set(preset)
        if self.crop_left_var.get() != item.crop_left:
            self.crop_left_var.set(item.crop_left)
        if self.crop_top_var.get() != item.crop_top:
            self.crop_top_var.set(item.crop_top)
        if self.crop_right_var.get() != item.crop_right:
            self.crop_right_var.set(item.crop_right)
        if self.crop_bottom_var.get() != item.crop_bottom:
            self.crop_bottom_var.set(item.crop_bottom)
        self.position_var.set(f"位置: x={item.x}, y={item.y}")
        self.size_var.set(f"尺寸: 裁剪后 {crop_width}x{crop_height}，当前输出 {width}x{height}")

    def refresh_canvas(self) -> None:
        self.sync_project_state()
        self.canvas.delete("all")

        placements, (layout_width, layout_height) = self.project.get_layout()
        canvas_width = max(self.canvas.winfo_width(), 100)
        canvas_height = max(self.canvas.winfo_height(), 100)

        fit_width = (canvas_width - 40) / max(layout_width, 1)
        fit_height = (canvas_height - 40) / max(layout_height, 1)
        self.canvas_scale = min(fit_width, fit_height, 1.0)
        self.canvas_offset_x = 20
        self.canvas_offset_y = 20

        preview_width = int(layout_width * self.canvas_scale)
        preview_height = int(layout_height * self.canvas_scale)
        self.canvas.create_rectangle(
            self.canvas_offset_x - 1,
            self.canvas_offset_y - 1,
            self.canvas_offset_x + preview_width + 1,
            self.canvas_offset_y + preview_height + 1,
            outline="#8892a0",
            fill=self.project.background,
        )

        self.render_cache = []
        for index, placement in enumerate(placements):
            item = placement["item"]
            assert isinstance(item, ImageItem)
            real_width = int(placement["width"])
            real_height = int(placement["height"])
            preview_w = max(1, int(real_width * self.canvas_scale))
            preview_h = max(1, int(real_height * self.canvas_scale))
            preview_x = int(self.canvas_offset_x + int(placement["x"]) * self.canvas_scale)
            preview_y = int(self.canvas_offset_y + int(placement["y"]) * self.canvas_scale)

            preview_image = item.render_scaled(width=preview_w, height=preview_h)
            preview_rgb = flatten_to_background(preview_image, ImageColor.getrgb(self.project.background))
            item.thumb_tk = ImageTk.PhotoImage(preview_rgb)
            image_id = self.canvas.create_image(preview_x, preview_y, anchor="nw", image=item.thumb_tk)

            border = "#22c55e" if index == self.selected_index else "#e5e7eb"
            border_id = self.canvas.create_rectangle(preview_x, preview_y, preview_x + preview_w, preview_y + preview_h, outline=border, width=2)
            text_id = self.canvas.create_text(preview_x + 8, preview_y + 8, anchor="nw", fill=border, text=str(index + 1), font=("Segoe UI", 10, "bold"))

            self.render_cache.append(
                {
                    "index": index,
                    "x": int(placement["x"]),
                    "y": int(placement["y"]),
                    "width": real_width,
                    "height": real_height,
                    "preview_x": preview_x,
                    "preview_y": preview_y,
                    "preview_w": preview_w,
                    "preview_h": preview_h,
                    "image_id": image_id,
                    "border_id": border_id,
                    "text_id": text_id,
                }
            )

        if not placements:
            self.canvas.create_text(
                canvas_width // 2,
                canvas_height // 2,
                text="点击“添加图片”\n或把图片拖到桌面快捷方式 / bat 启动器上打开",
                fill="#d1d5db",
                font=("Segoe UI", 16, "bold"),
            )

        self.canvas.configure(
            scrollregion=(
                0,
                0,
                self.canvas_offset_x + preview_width + 20,
                self.canvas_offset_y + preview_height + 20,
            )
        )

    def find_item_at_canvas(self, event_x: int, event_y: int) -> int | None:
        canvas_x = self.canvas.canvasx(event_x)
        canvas_y = self.canvas.canvasy(event_y)
        for entry in reversed(self.render_cache):
            x1 = entry["preview_x"]
            y1 = entry["preview_y"]
            x2 = x1 + entry["preview_w"]
            y2 = y1 + entry["preview_h"]
            if x1 <= canvas_x <= x2 and y1 <= canvas_y <= y2:
                return int(entry["index"])
        return None

    def on_canvas_press(self, event: tk.Event) -> None:
        hit_index = self.find_item_at_canvas(event.x, event.y)
        if hit_index is None:
            return
        self.selected_index = hit_index
        self.refresh_list(select_index=hit_index)
        self.update_selected_info()

        self.dragging = True
        self.drag_item_index = hit_index
        self.drag_start_x = int(self.canvas.canvasx(event.x))
        self.drag_start_y = int(self.canvas.canvasy(event.y))
        item = self.project.items[hit_index]
        self.drag_origin_x = item.x
        self.drag_origin_y = item.y
        for entry in self.render_cache:
            if int(entry["index"]) == hit_index:
                self.drag_preview_start_x = int(entry["preview_x"])
                self.drag_preview_start_y = int(entry["preview_y"])
                break

    def on_canvas_drag(self, event: tk.Event) -> None:
        if not self.dragging or self.drag_item_index is None:
            return

        item = self.project.items[self.drag_item_index]
        current_x = int(self.canvas.canvasx(event.x))
        current_y = int(self.canvas.canvasy(event.y))
        dx_real = int(round((current_x - self.drag_start_x) / max(self.canvas_scale, 0.0001)))
        dy_real = int(round((current_y - self.drag_start_y) / max(self.canvas_scale, 0.0001)))

        if self.project.mode == "free":
            item.x = max(self.project.padding, self.drag_origin_x + dx_real)
            item.y = max(self.project.padding, self.drag_origin_y + dy_real)
            self.position_var.set(f"位置: x={item.x}, y={item.y}")
            preview_x = int(self.canvas_offset_x + item.x * self.canvas_scale)
            preview_y = int(self.canvas_offset_y + item.y * self.canvas_scale)
            for entry in self.render_cache:
                if int(entry["index"]) != self.drag_item_index:
                    continue
                dx_preview = preview_x - int(entry["preview_x"])
                dy_preview = preview_y - int(entry["preview_y"])
                if dx_preview == 0 and dy_preview == 0:
                    break
                self.canvas.move(int(entry["image_id"]), dx_preview, dy_preview)
                self.canvas.move(int(entry["border_id"]), dx_preview, dy_preview)
                self.canvas.move(int(entry["text_id"]), dx_preview, dy_preview)
                entry["preview_x"] = preview_x
                entry["preview_y"] = preview_y
                break
            return

        if self.project.mode == "horizontal":
            item_center = self.drag_origin_x + dx_real + item.scaled_size[0] // 2
            centers = []
            cursor = self.project.padding
            for index, current_item in enumerate(self.project.items):
                width, _ = current_item.scaled_size
                centers.append((index, cursor + width // 2))
                cursor += width + self.project.gap
            new_index = sum(1 for _, center in centers if item_center > center) - 1
            new_index = max(0, min(new_index + 1, len(self.project.items) - 1))
            if new_index != self.drag_item_index:
                self.selected_index = self.project.move_item(self.drag_item_index, new_index)
                self.drag_item_index = self.selected_index
                self.refresh_all(select_index=self.selected_index)
            return

        if self.project.mode == "vertical":
            item_center = self.drag_origin_y + dy_real + item.scaled_size[1] // 2
            centers = []
            cursor = self.project.padding
            for index, current_item in enumerate(self.project.items):
                _, height = current_item.scaled_size
                centers.append((index, cursor + height // 2))
                cursor += height + self.project.gap
            new_index = sum(1 for _, center in centers if item_center > center) - 1
            new_index = max(0, min(new_index + 1, len(self.project.items) - 1))
            if new_index != self.drag_item_index:
                self.selected_index = self.project.move_item(self.drag_item_index, new_index)
                self.drag_item_index = self.selected_index
                self.refresh_all(select_index=self.selected_index)
            return

        if self.project.mode in {"flow", "grid"}:
            canvas_x = int(self.canvas.canvasx(event.x))
            canvas_y = int(self.canvas.canvasy(event.y))
            nearest_index = self.drag_item_index
            nearest_distance = None
            for entry in self.render_cache:
                center_x = int(entry["preview_x"]) + int(entry["preview_w"]) // 2
                center_y = int(entry["preview_y"]) + int(entry["preview_h"]) // 2
                distance = abs(canvas_x - center_x) + abs(canvas_y - center_y)
                if nearest_distance is None or distance < nearest_distance:
                    nearest_distance = distance
                    nearest_index = int(entry["index"])
            if nearest_index != self.drag_item_index:
                self.selected_index = self.project.move_item(self.drag_item_index, nearest_index)
                self.drag_item_index = self.selected_index
                self.refresh_all(select_index=self.selected_index)

    def on_canvas_release(self, event: tk.Event) -> None:
        self.dragging = False
        self.drag_item_index = None
        self.update_selected_info()
        if self.project.mode == "free":
            self.refresh_canvas()


def run_gui(initial_paths: list[Path]) -> int:
    root = TkinterDnD.Tk()
    project = StitchProject()
    if initial_paths:
        project.add_images(initial_paths)
    app = StitcherApp(root, project)
    root.after(100, app.refresh_canvas)
    root.mainloop()
    return 0


def main() -> int:
    args = parse_args()
    try:
        image_paths = normalize_paths(args.images)
        if args.gui or not image_paths:
            return run_gui(image_paths)
        return run_cli(args)
    except Exception as exc:
        if args.gui or not args.images:
            hidden_root = tk.Tk()
            hidden_root.withdraw()
            messagebox.showerror("图片拼接失败", str(exc))
            hidden_root.destroy()
            return 1
        raise


if __name__ == "__main__":
    raise SystemExit(main())
