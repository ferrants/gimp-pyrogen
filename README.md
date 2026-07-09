# AI Image Gen — GIMP 3.0 plugin

Generate and edit images with **Google Gemini ("Nano Banana")** or **OpenAI GPT Image**
directly inside GIMP. Results drop in as a **new layer**, optionally using your current
**selection, layer, or the whole image** as context.

> Menu: **Filters → AI → AI Image Gen…**
> (The plugin folder/procedure keep the internal name `gimp-pyrogen`.)

![The AI Image Gen dialog in GIMP](img/dialog.png)

## Features

- **Two providers, direct APIs** — Google Gemini (`gemini-3-pro-image-preview`,
  `gemini-2.0-flash-exp-image-generation`) and OpenAI (`gpt-image-1`).
- **Context modes** — none (text-to-image), current **selection**, **whole image**,
  or **active layer only**. The selection/layer pixels are sent to the model so your
  prompt acts as an edit instruction.
- **Smart placement** — the result is scaled to **fit** its context box (aspect
  preserved, centered) or **stretched to fill** it. So a 1024px model output lands back
  at the size of your selection instead of overflowing it.
- **Reference images** — attach one or more image files as extra context.
- **Aspect ratio** — real sizes for OpenAI; a prompt hint for Gemini.
- **Live progress** — generation runs on a background thread with a spinner/progress bar;
  the UI never freezes. The dialog **stays open** so you can iterate, and it **remembers**
  your last settings.

## Why no `pip install`

The plugin uses the **Python standard library only** (`urllib`/`json`/`base64`) and calls
each provider's REST endpoint directly — no `google-genai`, `openai`, or `replicate`
packages. This is deliberate: the **Flatpak GIMP** bundles a read-only Python with no
`pip`, so third-party packages can't be installed the normal way. Stdlib-only means the
plugin works with zero dependency setup, including on Flatpak (which has `network` and
`host` filesystem permissions).

## Requirements

- **GIMP 3.0 or newer** (tested on Flatpak GIMP 3.2).
- A Google and/or OpenAI API key (see below). Image generation is a **paid** API call.

## Install

```bash
git clone https://github.com/ferrants/gimp-pyrogen ~/code/gimp-pyrogen
cd ~/code/gimp-pyrogen
./install.sh            # symlinks the plugin into your GIMP plug-ins dir
```

`install.sh` auto-detects your GIMP config dir (e.g. `~/.config/GIMP/3.2`). Options:

- `./install.sh --copy` — copy the folder instead of symlinking.
- `./install.sh --config-dir ~/.config/GIMP/3.2` — install into a specific version dir.
- Snap GIMP config lives under `~/snap/gimp/current/.config/GIMP/<ver>` — pass it with
  `--config-dir`.

Then **restart GIMP**. A symlink install means edits to the repo are picked up on the next
GIMP restart — handy for development.

### Manual install

Copy this folder to `<GIMP config>/plug-ins/gimp-pyrogen/`, make the script executable, and
restart GIMP:

```bash
cp -r ~/code/gimp-pyrogen ~/.config/GIMP/3.2/plug-ins/gimp-pyrogen
chmod +x ~/.config/GIMP/3.2/plug-ins/gimp-pyrogen/gimp-pyrogen.py
```

(The folder name **must** match the `.py` filename: `gimp-pyrogen/gimp-pyrogen.py`.)

## Credentials setup

Keys are read from **single-line files in your home directory**. Environment variables are
supported as a fallback, but note the **Flatpak sandbox does not forward host env vars**,
so the files are the reliable option.

**Google (Gemini / Nano Banana):**

```bash
printf '%s' 'YOUR_GOOGLE_AI_STUDIO_KEY' > ~/.google_ai_credentials
chmod 600 ~/.google_ai_credentials
```

Get a key at <https://aistudio.google.com/apikey>. Env fallback: `GOOGLE_GENAI_API_KEY`.

**OpenAI (GPT Image):**

```bash
printf '%s' 'sk-YOUR_OPENAI_KEY' > ~/.openai_credentials
chmod 600 ~/.openai_credentials
```

Get a key at <https://platform.openai.com/api-keys>. Env fallback: `OPENAI_API_KEY`.
(OpenAI image generation requires a verified organization on your account.)

You only need the key(s) for the provider(s) you use. The key is never printed or logged.

## Usage

1. Open or create an image, optionally make a selection or pick a layer.
2. **Filters → AI → AI Image Gen…**
3. Enter a prompt, choose **Provider / Model / Context / Aspect**, then **Generate**
   (or **Ctrl+Enter**). The result is added as a new layer; the dialog stays open to iterate.

## Uninstall

```bash
rm ~/.config/GIMP/3.2/plug-ins/gimp-pyrogen    # symlink, or -rf for a copy
```

## Credits & license

- GIMP 3.0 plugin scaffolding patterned after Josh Ellithorpe's MIT-licensed
  [Dream Prompter](https://github.com/zquestz/dream-prompter).
- MIT licensed — see [LICENSE](LICENSE).
