---
title: AR Studio
emoji: 🎬
colorFrom: purple
colorTo: pink
sdk: gradio
sdk_version: 5.40.0
app_file: app.py
---

# AR Studio — AI Movie Recap

Gemini video understanding → Burmese recap → Chou Pro TTS/SRT → FFmpeg → 9:16 MP4.

## Required Secrets

Use Hugging Face Space Settings → Secrets:

- `GEMINI_API_KEY`
- `HF_TOKEN` (only if Chou Space is private)
- `ADMIN_PASSWORD` (optional)
- `GEMINI_MODEL` (optional, default `gemini-3.7-flash`)
- `CHOU_TTS_SPACE` (optional, default `Steve2412/Chou-Pro-TTS-SRT`)
- `CHOU_ENDPOINT` (optional)
- `CHOU_LANGUAGE` (optional, default `my`)
- `CHOU_VOICE` (optional)

The web Settings tab also accepts Gemini/Chou settings for the current browser session. API keys are deliberately NOT written to disk by the app.

## Free hosting note

Hugging Face documents that free personal accounts can host up to two Gradio Spaces on ZeroGPU, while compute choices and limits vary. Long video processing can hit compute, quota, storage, or timeout limits.

## Gemini video limits

Gemini's current documentation says the Files API supports video and is recommended for large/long files; free-tier file size is documented up to 2GB, while paid limits are higher. Quotas and model availability can change.

## Chou TTS/SRT

The app discovers the Gradio API using `view_api()` instead of assuming `/predict`. If your Chou Space has a custom or unusual endpoint/input schema, copy the endpoint name from its Use via API / Agents information and put it into `CHOU_ENDPOINT`, then adjust the provider mapping if needed.

## Security

Never put API keys in frontend JavaScript or public repository files. Hugging Face Secrets are the recommended persistent secret store. Public Space source code is visible, so keep secrets out of source code.

## Copyright

Only process videos you have the right or permission to use. The narration is generated as original commentary/summary and should not reproduce long original dialogue or screenplay text.
