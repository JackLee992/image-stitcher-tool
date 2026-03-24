# Image Stitcher Tool

A Windows desktop image stitcher with an interactive GUI.

It supports quick collage building, flow/grid layouts, manual free placement, wallpaper ratio presets, project save/load, and one-click wallpaper export.

## Features

- Drag images into the open window
- Horizontal, vertical, flow, grid, and free layouts
- Waterfall-style flow layout with auto multi-column balancing
- Manual flow card sizing: normal / large / extra large
- Per-image scale and crop controls
- Project save/load with `.stitch.json`
- Wallpaper presets for common desktop, ultrawide, and phone ratios
- Detect current screen ratio and recommend a wallpaper preset
- Export and set as Windows desktop wallpaper
- Preserve image clarity by avoiding unnecessary downscaling in export

## Wallpaper Presets

- `desktop_16_9`
- `desktop_16_10`
- `ultrawide_21_9`
- `superwide_32_9`
- `phone_9_16`
- `phone_19_5_9`
- `phone_20_9`

## Quick Start

### GUI

Run:

```powershell
python .\stitch_images.py --gui
```

Or double-click:

```text
launch_image_stitcher.bat
```

### CLI

Basic horizontal stitch:

```powershell
python .\stitch_images.py 1.jpg 2.jpg 3.jpg -o merged.jpg --mode horizontal
```

Grid layout:

```powershell
python .\stitch_images.py 1.jpg 2.jpg 3.jpg -o grid.jpg --mode grid --columns 3
```

Wallpaper export:

```powershell
python .\stitch_images.py 1.jpg 2.jpg -o wallpaper.jpg --mode flow --columns 2 --wallpaper ultrawide_21_9
```

## Main Options

- `--mode` `horizontal` / `vertical` / `flow` / `grid` / `free`
- `--height` target height for horizontal mode
- `--width` target width for vertical / flow / grid modes
- `--columns` number of columns for flow / grid
- `--gap` gap between images
- `--padding` canvas padding
- `--wallpaper` wallpaper ratio preset
- `--bg` background color
- `--quality` JPG/WebP output quality
- `--gui` force GUI mode

## Project Files

Project files use the `.stitch.json` extension and store:

- image paths and order
- layout mode
- wallpaper preset
- columns, gap, padding
- per-image crop, scale, and flow span
- free layout coordinates

## Notes

- The tool is designed for Windows desktop usage.
- Wallpaper setting currently uses the Windows desktop wallpaper API.
- Export prefers keeping image resolution over forcing a smaller target canvas.
