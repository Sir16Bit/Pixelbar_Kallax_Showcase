
from flask import Flask, request, render_template_string
import qrcode
from qrcode.constants import (
    ERROR_CORRECT_L,
    ERROR_CORRECT_M,
    ERROR_CORRECT_Q,
    ERROR_CORRECT_H,
)
from io import BytesIO
import base64
import json
from urllib.parse import urlparse

app = Flask(__name__)

DISPLAY_WIDTH = 296
DISPLAY_HEIGHT = 128

ERROR_LEVELS = {
    "L": ERROR_CORRECT_L,
    "M": ERROR_CORRECT_M,
    "Q": ERROR_CORRECT_Q,
    "H": ERROR_CORRECT_H,
}


def valid_url(value):
    try:
        parsed = urlparse(value)
        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and not any(char.isspace() for char in value)
        )
    except ValueError:
        return False


def make_qr(url, error_level):
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_LEVELS[error_level],
        box_size=8,
        border=4,
    )
    qr.add_data(url)
    qr.make(fit=True)

    # Keep the original QR preview unchanged.
    image = qr.make_image(
        fill_color="black",
        back_color="white",
    ).convert("RGB")

    buffer = BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")

    # Remove the quiet-zone border from the JSON matrix only.
    full_matrix = qr.get_matrix()
    matrix = [row[4:-4] for row in full_matrix[4:-4]]

    return matrix, f"data:image/png;base64,{encoded}"


def build_box_commands(matrix, pixel_scale, left_margin, bottom_margin):
    rows = len(matrix)
    cols = len(matrix[0])

    qr_width = cols * pixel_scale
    qr_height = rows * pixel_scale

    # Margins are fixed display pixels, not multiplied by pixel_scale.
    origin_x = left_margin
    origin_y = DISPLAY_HEIGHT - bottom_margin - qr_height

    if origin_x + qr_width > DISPLAY_WIDTH:
        raise ValueError(
            "The QR code is too wide for the display. Reduce the pixel scale "
            "or left margin, or use a shorter URL."
        )

    if qr_height + bottom_margin > DISPLAY_HEIGHT:
        raise ValueError(
            "The QR code is too tall for the display. Reduce the pixel scale "
            "or bottom margin, or use a shorter URL."
        )

    # Finder patterns in the matrix without the quiet-zone border.
    finder_regions = [
        (0, 0),
        (cols - 7, 0),
        (0, rows - 7),
    ]

    def in_finder_region(row, col):
        return any(
            x <= col < x + 7 and y <= row < y + 7
            for x, y in finder_regions
        )

    commands = []
    active = {}

    # Merge adjacent black modules into rectangles, excluding finder targets.
    for row in range(rows):
        runs = []
        col = 0

        while col < cols:
            if matrix[row][col] and not in_finder_region(row, col):
                start = col

                while (
                    col < cols
                    and matrix[row][col]
                    and not in_finder_region(row, col)
                ):
                    col += 1

                runs.append((start, col - start))
            else:
                col += 1

        current = set(runs)

        for run, start_row in list(active.items()):
            if run not in current:
                x_module, width_modules = run
                height_modules = row - start_row

                commands.append({
                    "box": [
                        origin_x + x_module * pixel_scale,
                        origin_y + start_row * pixel_scale,
                        width_modules * pixel_scale,
                        height_modules * pixel_scale,
                        1,
                    ]
                })
                del active[run]

        for run in runs:
            if run not in active:
                active[run] = row

    for run, start_row in active.items():
        x_module, width_modules = run
        height_modules = rows - start_row

        commands.append({
            "box": [
                origin_x + x_module * pixel_scale,
                origin_y + start_row * pixel_scale,
                width_modules * pixel_scale,
                height_modules * pixel_scale,
                1,
            ]
        })

    # Draw each finder target once, on top of the other modules.
    for x_module, y_module in finder_regions:
        x = origin_x + x_module * pixel_scale
        y = origin_y + y_module * pixel_scale

        commands.extend([
            {
                "box": [
                    x, y,
                    7 * pixel_scale, 7 * pixel_scale,
                    1,
                ]
            },
            {
                "box": [
                    x + pixel_scale,
                    y + pixel_scale,
                    5 * pixel_scale,
                    5 * pixel_scale,
                    0,
                ]
            },
            {
                "box": [
                    x + 2 * pixel_scale,
                    y + 2 * pixel_scale,
                    3 * pixel_scale,
                    3 * pixel_scale,
                    1,
                ]
            },
        ])

    return commands


HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>QR Code and Display JSON Generator</title>

    <style>
        * {
            box-sizing: border-box;
        }

        body {
            font-family: Arial, sans-serif;
            max-width: 1400px;
            margin: 28px auto;
            padding: 0 18px;
            color: #222;
        }

        h1 { font-size: 25px; }
        h2 { font-size: 19px; }

        .settings {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
            gap: 18px;
            margin: 20px 0;
        }

        .setting {
            display: flex;
            flex-direction: column;
            gap: 8px;
        }

        input[type="url"],
        select,
        textarea,
        button {
            font: inherit;
        }

        input[type="url"],
        select {
            width: 100%;
            padding: 9px;
        }

        input[type="range"] {
            width: 100%;
        }

        button {
            border: 0;
            border-radius: 5px;
            padding: 10px 15px;
            cursor: pointer;
            background: #1769d2;
            color: white;
        }

        button:hover { background: #0f55ad; }

        .output-grid {
            display: grid;
            grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.2fr);
            gap: 8px;
            align-items: start;
            margin-top: 24px;
        }

        .panel { min-width: 0; }

        .qr-image {
            display: block;
            max-width: 100%;
            height: auto;
            image-rendering: pixelated;
            border: 1px solid #ddd;
            background: white;
        }

        .preview-viewport {
            width: 100%;
            min-height: 160px;
            overflow: auto;
            padding: 8px;
            border: 1px solid #ddd;
            background: #eee;
        }

        #jsonPreview {
            display: block;
            width: 592px;
            height: 256px;
            max-width: none;
            image-rendering: pixelated;
            background: white;
        }

        textarea {
            width: 100%;
            height: 340px;
            resize: vertical;
            padding: 10px;
            font-family: monospace;
            font-size: 12px;
            white-space: pre;
        }

        .button-row {
            display: flex;
            gap: 10px;
            flex-wrap: wrap;
            margin: 10px 0;
        }

        .error {
            color: #b00020;
            margin-top: 12px;
        }

        .muted {
            color: #555;
            font-size: 13px;
        }

        @media (max-width: 720px) {
            .output-grid {
                grid-template-columns: 1fr;
                gap: 18px;
            }
        }
    </style>
</head>
<body>
    <h1>QR Code and Display JSON Generator</h1>

    <form method="post">
        <div class="setting">
            <label for="url">URL</label>
            <input
                type="url"
                id="url"
                name="url"
                placeholder="https://example.com"
                value="{{ url }}"
                required
            >
        </div>

        <div class="settings">
            <div class="setting">
                <label for="errorLevel">QR error correction</label>
                <select id="errorLevel" name="error_level">
                    {% for level in ["L", "M", "Q", "H"] %}
                    <option
                        value="{{ level }}"
                        {% if error_level == level %}selected{% endif %}
                    >{{ level }}</option>
                    {% endfor %}
                </select>
            </div>

            <div class="setting">
                <label for="pixelScale">
                    JSON pixel scale:
                    <span id="pixelScaleValue">{{ pixel_scale }}</span>
                    px/module
                </label>
                <input
                    type="range"
                    id="pixelScale"
                    name="pixel_scale"
                    min="1"
                    max="5"
                    step="1"
                    value="{{ pixel_scale }}"
                >
            </div>

            <div class="setting">
                <label for="leftMargin">
                    Left margin:
                    <span id="leftMarginValue">{{ left_margin }}</span> px
                </label>
                <input
                    type="range"
                    id="leftMargin"
                    name="left_margin"
                    min="0"
                    max="40"
                    step="1"
                    value="{{ left_margin }}"
                >
            </div>

            <div class="setting">
                <label for="bottomMargin">
                    Bottom margin:
                    <span id="bottomMarginValue">{{ bottom_margin }}</span> px
                </label>
                <input
                    type="range"
                    id="bottomMargin"
                    name="bottom_margin"
                    min="0"
                    max="40"
                    step="1"
                    value="{{ bottom_margin }}"
                >
            </div>
        </div>

        <button type="submit">Generate</button>
    </form>

    {% if error %}
        <p class="error">{{ error }}</p>
    {% endif %}

    {% if qr_image %}
    <div class="output-grid">
        <section class="panel">
            <h2>QR Code Preview</h2>
            <img class="qr-image" src="{{ qr_image }}" alt="Generated QR code">
        </section>

        <section class="panel">
            <h2>JSON Output Image Preview</h2>

            <div class="setting">
                <label for="previewScale">
                    Preview zoom:
                    <span id="previewScaleValue">2</span>×
                </label>
                <input
                    type="range"
                    id="previewScale"
                    min="1"
                    max="4"
                    step="1"
                    value="2"
                >
            </div>

            <div class="preview-viewport" id="previewViewport">
                <canvas id="jsonPreview" width="296" height="128"></canvas>
            </div>

            <p class="muted">Display resolution: 296 × 128 pixels</p>
        </section>
    </div>

    <section class="panel">
        <h2>JSON Box Commands</h2>
        <div class="button-row">
            <button type="button" id="copyButton">Copy Output</button>
        </div>

        <textarea id="jsonOutput" readonly spellcheck="false">{{ json_output }}</textarea>
        <p class="muted" id="copyStatus" aria-live="polite"></p>
    </section>
    {% endif %}

    <script>
        function connectSlider(sliderId, labelId) {
            const slider = document.getElementById(sliderId);
            const label = document.getElementById(labelId);

            if (slider && label) {
                slider.addEventListener("input", () => {
                    label.textContent = slider.value;
                });
            }
        }

        connectSlider("pixelScale", "pixelScaleValue");
        connectSlider("leftMargin", "leftMarginValue");
        connectSlider("bottomMargin", "bottomMarginValue");

        const jsonOutput = document.getElementById("jsonOutput");
        const copyButton = document.getElementById("copyButton");
        const copyStatus = document.getElementById("copyStatus");

        if (copyButton && jsonOutput) {
            copyButton.addEventListener("click", async () => {
                try {
                    await navigator.clipboard.writeText(jsonOutput.value);
                    copyStatus.textContent = "Copied.";
                } catch (error) {
                    jsonOutput.focus();
                    jsonOutput.select();
                    const copied = document.execCommand("copy");

                    copyStatus.textContent = copied
                        ? "Copied."
                        : "Copy failed. Select and copy the output manually.";
                }
            });
        }

        const previewScale = document.getElementById("previewScale");
        const previewScaleValue = document.getElementById("previewScaleValue");
        const canvas = document.getElementById("jsonPreview");

        if (previewScale && canvas) {
            function updatePreviewZoom() {
                const zoom = Number(previewScale.value);
                previewScaleValue.textContent = zoom;

                canvas.style.width = `${296 * zoom}px`;
                canvas.style.height = `${128 * zoom}px`;
            }

            previewScale.addEventListener("input", updatePreviewZoom);
            updatePreviewZoom();
        }

        const commands = {{ commands_json | safe }};

        if (canvas && Array.isArray(commands)) {
            const ctx = canvas.getContext("2d");
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 0, canvas.width, canvas.height);

            for (const command of commands) {
                if (!command.box || command.box.length !== 5) continue;

                const [x, y, width, height, color] = command.box;
                ctx.fillStyle = color === 1 ? "#000000" : "#ffffff";
                ctx.fillRect(x, y, width, height);
            }
        }
    </script>
</body>
</html>
"""


@app.route("/", methods=["GET", "POST"])
def index():
    url = ""
    error_level = "M"
    pixel_scale = 3
    left_margin = 3
    bottom_margin = 3

    qr_image = None
    json_output = ""
    commands = []
    error = None

    if request.method == "POST":
        url = request.form.get("url", "").strip()
        error_level = request.form.get("error_level", "M")

        try:
            pixel_scale = int(request.form.get("pixel_scale", 3))
            left_margin = int(request.form.get("left_margin", 3))
            bottom_margin = int(request.form.get("bottom_margin", 3))

            if pixel_scale not in range(1, 6):
                raise ValueError("Pixel scale must be between 1 and 5.")
            if not 0 <= left_margin <= 40:
                raise ValueError("Left margin must be between 0 and 40 pixels.")
            if not 0 <= bottom_margin <= 40:
                raise ValueError("Bottom margin must be between 0 and 40 pixels.")
            if error_level not in ERROR_LEVELS:
                raise ValueError("Invalid error correction level.")
            if not valid_url(url):
                raise ValueError(
                    "Enter a valid URL beginning with http:// or https://."
                )

            matrix, qr_image = make_qr(url, error_level)
            commands = build_box_commands(
                matrix, pixel_scale, left_margin, bottom_margin
            )

            json_output = (
                "[\n"
                + ",\n".join(
                    json.dumps(command, separators=(",", ":"))
                    for command in commands
                )
                + "\n]"
            )

        except (ValueError, TypeError) as exc:
            error = str(exc)
            qr_image = None
            json_output = ""
            commands = []

    return render_template_string(
        HTML,
        url=url,
        error_level=error_level,
        pixel_scale=pixel_scale,
        left_margin=left_margin,
        bottom_margin=bottom_margin,
        qr_image=qr_image,
        json_output=json_output,
        commands_json=json.dumps(commands),
        error=error,
    )


if __name__ == "__main__":
    app.run(debug=True)
