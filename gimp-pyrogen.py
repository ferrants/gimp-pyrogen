#!/usr/bin/env python3
"""
gimp-pyrogen — AI image generation for GIMP 3.0
========================
Generate and edit images with Google Gemini ("Nano Banana") or OpenAI GPT Image,
straight from GIMP, dropping the result in as a new layer.

Why stdlib-only for the network calls: the Flatpak GIMP bundles a read-only
Python 3.13 with no pip, so third-party SDKs (google-genai / openai / replicate)
can't be installed the normal way. Both providers are plain REST endpoints, so
we call them directly with urllib and sidestep the dependency problem entirely.
The Flatpak has `network` + `host` permissions, so this works with no setup.

Keys (single line each; never printed):
  Google  ->  ~/.google_ai_credentials   or  $GOOGLE_GENAI_API_KEY
  OpenAI  ->  ~/.openai_credentials       or  $OPENAI_API_KEY

GIMP 3.0 scaffolding patterned after Josh Ellithorpe's MIT-licensed
Dream Prompter plugin. Model IDs match ~/code/skills/google-ai-image.
"""

import base64
import json
import mimetypes
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import gi

gi.require_version("Gimp", "3.0")
gi.require_version("GimpUi", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gimp, GimpUi, Gio, GLib, Gtk  # noqa: E402

SETTINGS_PATH = Path(__file__).resolve().parent / "settings.json"
GOOGLE_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
HTTP_TIMEOUT = 180

# provider id -> (menu label, [(model label, model id), ...])
PROVIDERS = [
    (
        "google",
        "Google — Gemini (Nano Banana)",
        [
            ("Nano Banana Pro — Gemini 3 Pro (best)", "gemini-3-pro-image-preview"),
            ("Nano Banana — Gemini 2.0 Flash (fast)", "gemini-2.0-flash-exp-image-generation"),
        ],
    ),
    (
        "openai",
        "OpenAI — GPT Image",
        [("GPT Image 1", "gpt-image-1")],
    ),
]

CONTEXT_MODES = [
    ("None (text only)", "none"),
    ("Selection (falls back to whole image)", "selection"),
    ("Whole image (flattened)", "whole"),
    ("Active layer only", "layer"),
]

ASPECTS = [
    ("Default / Auto", ""),
    ("1:1 Square", "1:1"),
    ("16:9 Landscape", "16:9"),
    ("9:16 Portrait", "9:16"),
    ("4:3", "4:3"),
    ("3:4", "3:4"),
]

# OpenAI gpt-image-1 only accepts a fixed set of sizes.
OPENAI_SIZE = {
    "": "auto",
    "1:1": "1024x1024",
    "16:9": "1536x1024",
    "9:16": "1024x1536",
    "4:3": "1536x1024",
    "3:4": "1024x1536",
}


# --------------------------------------------------------------------------- #
# Keys & small HTTP helpers
# --------------------------------------------------------------------------- #
def _read_key(path: str, env: str, label: str) -> str:
    creds = Path(path).expanduser()
    if creds.exists():
        key = creds.read_text().strip()
        if key:
            return key
    key = os.environ.get(env, "").strip()
    if key:
        return key
    raise RuntimeError(
        f"No {label} API key found. Put your key (single line) in "
        f"{creds} or set ${env}."
    )


def load_image_file(path: str):
    p = Path(path).expanduser()
    if not p.exists():
        raise RuntimeError(f"Reference image not found: {p}")
    mime, _ = mimetypes.guess_type(str(p))
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    return p.read_bytes(), mime


def _http_post_json(url: str, headers: dict, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    return _send(req)


def _send(req) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"API HTTP {exc.code}: {detail[:600]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error: {exc.reason}") from exc


def _multipart(fields: dict, files: list):
    """Encode multipart/form-data. files: [(name, filename, mime, bytes), ...]."""
    boundary = f"----gimppyrogen{os.getpid()}z{len(files)}boundary"
    b = bytearray()
    for key, val in fields.items():
        b += f"--{boundary}\r\n".encode()
        b += f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode()
        b += f"{val}\r\n".encode()
    for name, filename, mime, data in files:
        b += f"--{boundary}\r\n".encode()
        b += (
            f'Content-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\n'
        ).encode()
        b += f"Content-Type: {mime}\r\n\r\n".encode()
        b += data + b"\r\n"
    b += f"--{boundary}--\r\n".encode()
    return bytes(b), f"multipart/form-data; boundary={boundary}"


# --------------------------------------------------------------------------- #
# Providers -> (image_bytes, text_note)
# --------------------------------------------------------------------------- #
def google_generate(prompt, model, context_png, reference_paths, aspect):
    key = _read_key("~/.google_ai_credentials", "GOOGLE_GENAI_API_KEY", "Google")
    parts = []
    if context_png:
        parts.append(
            {"inlineData": {"mimeType": "image/png",
                            "data": base64.b64encode(context_png).decode("ascii")}}
        )
    for path in reference_paths:
        data, mime = load_image_file(path)
        parts.append(
            {"inlineData": {"mimeType": mime,
                            "data": base64.b64encode(data).decode("ascii")}}
        )
    text = prompt
    if aspect:
        text += f"\n\nGenerate the image with a {aspect} aspect ratio."
    parts.append({"text": text})

    data = _http_post_json(
        f"{GOOGLE_BASE}/{model}:generateContent",
        {"x-goog-api-key": key},
        {"contents": [{"parts": parts}],
         "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}},
    )

    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"No candidates returned: {json.dumps(data)[:400]}")
    cand = candidates[0]
    if "SAFETY" in str(cand.get("finishReason", "")).upper():
        raise RuntimeError("Blocked by safety filters.")
    note = ""
    for part in (cand.get("content") or {}).get("parts") or []:
        inline = part.get("inlineData") or part.get("inline_data")
        if inline and inline.get("data"):
            return base64.b64decode(inline["data"]), note
        if part.get("text"):
            note = part["text"]
    raise RuntimeError("No image in response." + (f" Model said: {note[:300]}" if note else ""))


def openai_generate(prompt, model, context_png, reference_paths, aspect):
    key = _read_key("~/.openai_credentials", "OPENAI_API_KEY", "OpenAI")
    size = OPENAI_SIZE.get(aspect, "auto")

    images = []
    if context_png:
        images.append(("context.png", "image/png", context_png))
    for path in reference_paths:
        data, mime = load_image_file(path)
        ext = "png" if "png" in mime else "jpg"
        images.append((f"ref.{ext}", mime, data))

    if images:  # edits endpoint accepts input images (multipart)
        fields = {"model": model, "prompt": prompt, "size": size, "n": "1"}
        files = [("image[]", name, mime, data) for name, mime, data in images]
        body, ctype = _multipart(fields, files)
        req = urllib.request.Request(
            "https://api.openai.com/v1/images/edits",
            data=body,
            headers={"Authorization": f"Bearer {key}", "Content-Type": ctype},
            method="POST",
        )
        data = _send(req)
    else:  # pure text-to-image
        data = _http_post_json(
            "https://api.openai.com/v1/images/generations",
            {"Authorization": f"Bearer {key}"},
            {"model": model, "prompt": prompt, "size": size, "n": 1},
        )

    items = data.get("data") or []
    if not items or not items[0].get("b64_json"):
        raise RuntimeError(f"No image in response: {json.dumps(data)[:400]}")
    return base64.b64decode(items[0]["b64_json"]), ""


def generate(provider_id, model, prompt, aspect, context_png, reference_paths):
    if provider_id == "openai":
        return openai_generate(prompt, model, context_png, reference_paths, aspect)
    return google_generate(prompt, model, context_png, reference_paths, aspect)


# --------------------------------------------------------------------------- #
# Context extraction (all GIMP calls -> must run on the main thread)
# --------------------------------------------------------------------------- #
def _image_to_png_bytes(img) -> bytes:
    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    tmp.close()
    try:
        gfile = Gio.File.new_for_path(tmp.name)
        if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, img, gfile, None):
            raise RuntimeError("GIMP failed to export the context image.")
        return Path(tmp.name).read_bytes()
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def extract_context(image, mode: str):
    """Return (png_bytes_or_None, target_box=(x, y, w, h))."""
    full_box = (0, 0, image.get_width(), image.get_height())
    if mode == "none":
        return None, full_box

    if mode == "layer":
        selected = image.get_selected_layers()
        if not selected:
            raise RuntimeError("No active layer to use as context.")
        layer = selected[0]
        ox, oy = layer.get_offsets()[-2:]
        box = (ox, oy, layer.get_width(), layer.get_height())
        tmp_img = Gimp.Image.new(layer.get_width(), layer.get_height(), Gimp.ImageBaseType.RGB)
        try:
            copy = Gimp.Layer.new_from_drawable(layer, tmp_img)
            tmp_img.insert_layer(copy, None, 0)
            copy.set_offsets(0, 0)
            tmp_img.flatten()
            return _image_to_png_bytes(tmp_img), box
        finally:
            tmp_img.delete()

    dup = image.duplicate()
    try:
        dup.flatten()
        box = full_box
        if mode == "selection":
            res = Gimp.Selection.bounds(image)  # (success, non_empty, x1, y1, x2, y2)
            non_empty, x1, y1, x2, y2 = res[-5:]
            if non_empty and x2 > x1 and y2 > y1:
                dup.crop(x2 - x1, y2 - y1, x1, y1)
                box = (x1, y1, x2 - x1, y2 - y1)
        return _image_to_png_bytes(dup), box
    finally:
        dup.delete()


def bytes_to_layer(image, image_bytes, name, box, fill):
    loader = GdkPixbuf.PixbufLoader()
    loader.write(image_bytes)
    loader.close()
    pixbuf = loader.get_pixbuf()
    if pixbuf is None:
        raise RuntimeError("Could not decode the returned image.")

    layer = Gimp.Layer.new_from_pixbuf(
        image, name, pixbuf, 100.0, Gimp.LayerMode.NORMAL, 0.0, 1.0
    )
    image.insert_layer(layer, None, 0)

    ox, oy, bw, bh = box
    lw, lh = layer.get_width(), layer.get_height()
    if lw > 0 and lh > 0 and bw > 0 and bh > 0:
        if fill:  # stretch exactly to the box
            new_w, new_h, off = bw, bh, (ox, oy)
        else:  # fit within the box, preserve aspect, center
            scale = min(bw / lw, bh / lh)
            new_w = max(1, round(lw * scale))
            new_h = max(1, round(lh * scale))
            off = (ox + (bw - new_w) // 2, oy + (bh - new_h) // 2)
        if (new_w, new_h) != (lw, lh):
            layer.scale(new_w, new_h, False)
        layer.set_offsets(*off)

    image.set_selected_layers([layer])
    return layer


# --------------------------------------------------------------------------- #
# Dialog with threaded generation + live progress
# --------------------------------------------------------------------------- #
RESP_CANCEL, RESP_GENERATE = 1, 2


class PyrogenDialog:
    def __init__(self, image):
        self.image = image
        self.reference_paths = []
        self.busy = False
        self.cancel = False
        self.pulse_id = 0
        self.start_time = 0.0
        self._build()
        self._load_settings()

    # -- construction ------------------------------------------------------- #
    def _build(self):
        GimpUi.init("gimp-pyrogen")
        self.dialog = GimpUi.Dialog(title="AI Image Gen", role="gimp-pyrogen",
                                    use_header_bar=True)
        self.dialog.set_default_size(500, -1)
        self.cancel_btn = self.dialog.add_button("_Cancel", RESP_CANCEL)
        self.dialog.add_button("_Close", Gtk.ResponseType.CLOSE)
        self.generate_btn = self.dialog.add_button("_Generate", RESP_GENERATE)
        self.generate_btn.get_style_context().add_class("suggested-action")
        self.dialog.set_default_response(RESP_GENERATE)
        self.dialog.connect("response", self._on_response)

        box = self.dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        box.add(Gtk.Label(label="Prompt:", xalign=0.0))
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(110)
        scroller.set_min_content_width(440)
        self.textview = Gtk.TextView()
        self.textview.set_wrap_mode(Gtk.WrapMode.WORD)
        self.textview.connect("key-press-event", self._on_key)
        scroller.add(self.textview)
        box.add(scroller)

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        box.add(grid)

        self.provider_combo = self._combo([p[1] for p in PROVIDERS])
        self.provider_combo.connect("changed", lambda _c: self._populate_models())
        self.model_combo = Gtk.ComboBoxText()
        self.context_combo = self._combo([c[0] for c in CONTEXT_MODES])
        self.aspect_combo = self._combo([a[0] for a in ASPECTS])
        self._row(grid, 0, "Provider:", self.provider_combo)
        self._row(grid, 1, "Model:", self.model_combo)
        self._row(grid, 2, "Context:", self.context_combo)
        self._row(grid, 3, "Aspect:", self.aspect_combo)
        self._populate_models()

        self.fill_check = Gtk.CheckButton(label="Stretch to fill selection/box (may distort)")
        box.add(self.fill_check)

        ref_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.add_ref_btn = Gtk.Button(label="Add reference image…")
        self.add_ref_btn.connect("clicked", self._add_refs)
        self.clear_ref_btn = Gtk.Button(label="Clear")
        self.clear_ref_btn.connect("clicked", self._clear_refs)
        self.refs_label = Gtk.Label(label="No reference images", xalign=0.0)
        ref_row.add(self.add_ref_btn)
        ref_row.add(self.clear_ref_btn)
        ref_row.pack_start(self.refs_label, True, True, 0)
        box.add(ref_row)

        prog_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.spinner = Gtk.Spinner()
        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(False)
        prog_row.add(self.spinner)
        prog_row.pack_start(self.progress, True, True, 0)
        box.add(prog_row)

        self.status_label = Gtk.Label(label="", xalign=0.0)
        self.status_label.set_line_wrap(True)
        box.add(self.status_label)

        self.inputs = [
            self.textview, self.provider_combo, self.model_combo,
            self.context_combo, self.aspect_combo, self.fill_check,
            self.add_ref_btn, self.clear_ref_btn,
        ]

    def _combo(self, labels):
        c = Gtk.ComboBoxText()
        for label in labels:
            c.append_text(label)
        c.set_active(0)
        return c

    def _row(self, grid, r, label, widget):
        grid.attach(Gtk.Label(label=label, xalign=0.0), 0, r, 1, 1)
        widget.set_hexpand(True)
        grid.attach(widget, 1, r, 1, 1)

    def _populate_models(self):
        self.model_combo.remove_all()
        for label, _ in PROVIDERS[max(0, self.provider_combo.get_active())][2]:
            self.model_combo.append_text(label)
        self.model_combo.set_active(0)

    # -- run loop ----------------------------------------------------------- #
    def run(self):
        self.dialog.show_all()
        self.spinner.hide()
        self.progress.hide()
        self.cancel_btn.hide()
        Gtk.main()
        self._save_settings()
        self.dialog.destroy()
        while Gtk.events_pending():
            Gtk.main_iteration()

    def _on_response(self, _dialog, rid):
        if rid == RESP_GENERATE:
            self._start()
        elif rid == RESP_CANCEL:
            self._cancel()
        else:  # CLOSE or window delete
            self.cancel = True
            Gtk.main_quit()

    def _on_key(self, _w, event):
        # Ctrl+Enter submits
        ctrl = event.state & Gtk.accelerator_get_default_mod_mask() & 0x4
        if ctrl and event.keyval in (65293, 65421):  # Return, KP_Enter
            self._start()
            return True
        return False

    # -- reference images --------------------------------------------------- #
    def _add_refs(self, _btn):
        chooser = Gtk.FileChooserDialog(
            title="Add reference image(s)", transient_for=self.dialog,
            action=Gtk.FileChooserAction.OPEN)
        chooser.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        chooser.add_button("_Add", Gtk.ResponseType.OK)
        chooser.set_select_multiple(True)
        img_filter = Gtk.FileFilter()
        img_filter.set_name("Images")
        img_filter.add_mime_type("image/*")
        chooser.add_filter(img_filter)
        if chooser.run() == Gtk.ResponseType.OK:
            self.reference_paths += list(chooser.get_filenames())
        chooser.destroy()
        self._update_refs_label()

    def _clear_refs(self, _btn):
        self.reference_paths = []
        self._update_refs_label()

    def _update_refs_label(self):
        n = len(self.reference_paths)
        if not n:
            self.refs_label.set_text("No reference images")
        else:
            names = ", ".join(os.path.basename(p) for p in self.reference_paths)
            self.refs_label.set_text(f"{n} reference(s): {names}"[:80])

    # -- generation --------------------------------------------------------- #
    def _start(self):
        if self.busy:
            return
        buf = self.textview.get_buffer()
        prompt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip()
        if not prompt:
            self._status("Please enter a prompt.", error=True)
            return

        provider_id = PROVIDERS[max(0, self.provider_combo.get_active())][0]
        models = PROVIDERS[max(0, self.provider_combo.get_active())][2]
        model = models[max(0, self.model_combo.get_active())][1]
        context_mode = CONTEXT_MODES[max(0, self.context_combo.get_active())][1]
        aspect = ASPECTS[max(0, self.aspect_combo.get_active())][1]

        try:  # GIMP calls -> main thread, before spawning the worker
            context_png, box = extract_context(self.image, context_mode)
        except Exception as exc:  # noqa: BLE001
            self._status(str(exc), error=True)
            return

        self._pending = {"prompt": prompt, "box": box, "fill": self.fill_check.get_active()}
        self.cancel = False
        self._set_busy(True)
        self.start_time = time.monotonic()
        threading.Thread(
            target=self._worker,
            args=(provider_id, model, prompt, aspect, context_png,
                  list(self.reference_paths)),
            daemon=True,
        ).start()

    def _worker(self, provider_id, model, prompt, aspect, context_png, refs):
        try:
            data, note = generate(provider_id, model, prompt, aspect, context_png, refs)
            GLib.idle_add(self._on_done, data, note, None)
        except Exception as exc:  # noqa: BLE001
            GLib.idle_add(self._on_done, None, "", str(exc))

    def _on_done(self, data, note, err):
        if self.cancel:
            self._set_busy(False)
            return False
        self._set_busy(False)
        if err:
            self._status(err, error=True)
            return False
        try:
            self.image.undo_group_start()
            try:
                bytes_to_layer(self.image, data,
                               f"AI image: {self._pending['prompt'][:40]}",
                               self._pending["box"], self._pending["fill"])
            finally:
                self.image.undo_group_end()
            Gimp.displays_flush()
            elapsed = time.monotonic() - self.start_time
            msg = f"Done ✓ ({elapsed:.1f}s)"
            if note.strip():
                msg += " — " + note.strip().splitlines()[0][:60]
            self._status(msg)
        except Exception as exc:  # noqa: BLE001
            self._status(str(exc), error=True)
        return False

    def _cancel(self):
        if not self.busy:
            return
        self.cancel = True
        self._set_busy(False)
        self._status("Cancelled. (An in-flight request may still finish server-side.)")

    def _set_busy(self, busy):
        self.busy = busy
        self.generate_btn.set_sensitive(not busy)
        for widget in self.inputs:
            widget.set_sensitive(not busy)
        if busy:
            self.cancel_btn.show()
            self.spinner.show()
            self.spinner.start()
            self.progress.show()
            self._status("Generating…")
            Gimp.progress_init("Generating AI image…")
            self.pulse_id = GLib.timeout_add(100, self._pulse)
        else:
            if self.pulse_id:
                GLib.source_remove(self.pulse_id)
                self.pulse_id = 0
            self.spinner.stop()
            self.spinner.hide()
            self.progress.hide()
            self.cancel_btn.hide()
            Gimp.progress_end()

    def _pulse(self):
        self.progress.pulse()
        try:
            Gimp.progress_pulse()
        except Exception:  # noqa: BLE001
            pass
        return True

    def _status(self, msg, error=False):
        if error:
            self.status_label.set_markup(
                f'<span foreground="#cc0000">{GLib.markup_escape_text(msg)}</span>')
        else:
            self.status_label.set_text(msg)

    # -- persistence -------------------------------------------------------- #
    def _load_settings(self):
        try:
            s = json.loads(SETTINGS_PATH.read_text())
        except Exception:  # noqa: BLE001
            return
        self._set_active_by(self.provider_combo, PROVIDERS, 0, s.get("provider"))
        self._populate_models()
        models = PROVIDERS[max(0, self.provider_combo.get_active())][2]
        for i, (_, mid) in enumerate(models):
            if mid == s.get("model"):
                self.model_combo.set_active(i)
        self._set_active_value(self.context_combo, CONTEXT_MODES, s.get("context"))
        self._set_active_value(self.aspect_combo, ASPECTS, s.get("aspect"))
        self.fill_check.set_active(bool(s.get("fill")))
        if s.get("prompt"):
            self.textview.get_buffer().set_text(s["prompt"])

    def _save_settings(self):
        buf = self.textview.get_buffer()
        prompt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        models = PROVIDERS[max(0, self.provider_combo.get_active())][2]
        data = {
            "provider": PROVIDERS[max(0, self.provider_combo.get_active())][0],
            "model": models[max(0, self.model_combo.get_active())][1],
            "context": CONTEXT_MODES[max(0, self.context_combo.get_active())][1],
            "aspect": ASPECTS[max(0, self.aspect_combo.get_active())][1],
            "fill": self.fill_check.get_active(),
            "prompt": prompt,
        }
        try:
            SETTINGS_PATH.write_text(json.dumps(data, indent=2))
        except Exception:  # noqa: BLE001
            pass

    def _set_active_by(self, combo, table, idx_field, value):
        for i, row in enumerate(table):
            if row[0] == value:
                combo.set_active(i)
                return
        combo.set_active(0)

    def _set_active_value(self, combo, table, value):
        for i, (_, val) in enumerate(table):
            if val == value:
                combo.set_active(i)
                return


# --------------------------------------------------------------------------- #
# Plugin registration
# --------------------------------------------------------------------------- #
def run(procedure, run_mode, image, drawables, config, run_data):
    if run_mode != Gimp.RunMode.INTERACTIVE:
        return procedure.new_return_values(Gimp.PDBStatusType.CALLING_ERROR, GLib.Error())
    PyrogenDialog(image).run()
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


class PyrogenPlugin(Gimp.PlugIn):
    def do_set_i18n(self, procname):
        return False

    def do_query_procedures(self):
        return ["gimp-pyrogen-generate"]

    def do_create_procedure(self, name):
        procedure = Gimp.ImageProcedure.new(
            self, name, Gimp.PDBProcType.PLUGIN, run, None
        )
        procedure.set_image_types("*")
        procedure.set_sensitivity_mask(
            Gimp.ProcedureSensitivityMask.DRAWABLE
            | Gimp.ProcedureSensitivityMask.NO_DRAWABLES
        )
        procedure.set_menu_label("AI Image Gen…")
        procedure.add_menu_path("<Image>/Filters/AI")
        procedure.set_documentation(
            "Generate/edit images with Google Gemini or OpenAI as a new layer",
            "Calls the provider's image API and inserts the result as a new layer.",
            name,
        )
        procedure.set_attribution("Matt Ferrante", "Matt Ferrante", "2026")
        return procedure


Gimp.main(PyrogenPlugin.__gtype__, sys.argv)
